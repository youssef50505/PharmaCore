"""The printed customer statement: the paper the pharmacist hands the customer must say what the screen says.

The screen's statement already ties (opening + movements = closing = the debt). The printed one is a second
place the same numbers can drift, so the rows are built by one function that the PDF and these tests share:
an opening row, one row per movement, and a closing row that equals the statement's own closing_balance.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custpdf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custpdf.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.guards import export_guard  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.customers.account_service import statement_document_rows, statement_document_subtitle  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

STATEMENT = {
    "customer": {"id": 7, "name_en": "Mona Ali", "name_ar": "منى علي", "phone": "01000000007"},
    "from": None, "to": None,
    "opening_balance": 0.0,
    "lines": [
        {"date": "2026-12-01T10:00:00", "type": "sale", "reference": "INV-2026-0001", "description": "Invoice INV-2026-0001",
         "description_ar": "فاتورة INV-2026-0001", "debit": 120.5, "credit": 0.0, "balance": 120.5},
        {"date": "2026-12-02T11:00:00", "type": "payment", "reference": "PAY-1", "description": "Payment (cash)",
         "description_ar": "دفعة (كاش)", "debit": 0.0, "credit": 20.5, "balance": 100.0},
    ],
    "closing_balance": 100.0, "current_debt_balance": 100.0, "unreconciled": 0.0,
}


class StatementDocumentRows(unittest.TestCase):
    def test_the_closing_row_is_what_the_customer_actually_owes(self):
        """The repro from the critic's render: 180 owed with no recorded movements must never print 0.00."""
        data = dict(STATEMENT, lines=[], opening_balance=0.0, closing_balance=0.0,
                    current_debt_balance=180.0, unreconciled=180.0)
        rows = statement_document_rows(data, "ar")
        self.assertEqual(rows[-1][-1], "١٨٠٫٠٠")
        self.assertNotIn("٠٫٠٠", [rows[-1][-1]])

    def test_the_bridge_row_carries_the_difference_so_the_column_adds_up(self):
        data = dict(STATEMENT, current_debt_balance=180.0, unreconciled=80.0)
        rows = statement_document_rows(data, "en")
        body = rows[1:-1]
        debit = sum(float(r[2]) for r in body)
        credit = sum(float(r[3]) for r in body)
        self.assertAlmostEqual(float(rows[0][-1]) + debit - credit, float(rows[-1][-1]), places=2)
        self.assertEqual(rows[-1][-1], "180.00")

    def test_no_bridge_row_when_the_movements_reach_the_debt(self):
        rows = statement_document_rows(STATEMENT, "en")
        self.assertEqual(len(rows), 4)  # opening, two movements, closing
        self.assertEqual(rows[-1][-1], "100.00")

    def test_arabic_money_and_dates_carry_no_ascii_digit(self):
        """The reference stays Latin on purpose (an invoice number must match the invoice), so the guard is on the
        cells the customer adds up: date, debit, credit, balance."""
        rows = statement_document_rows(STATEMENT, "ar")
        money_and_dates = [cell for row in rows for cell in (row[0], row[2], row[3], row[4])]
        flat = " ".join(money_and_dates)
        self.assertFalse([c for c in flat if c in "0123456789"], flat)
        self.assertIn("١٢٠٫٥٠", flat)

    def test_english_rows_keep_latin_digits_and_name_the_customer(self):
        rows = statement_document_rows(STATEMENT, "en")
        self.assertEqual(rows[-1][-1], "100.00")
        self.assertIn("Mona Ali", statement_document_subtitle(STATEMENT, "en"))

    def test_the_arabic_subtitle_names_the_customer_in_arabic(self):
        self.assertIn("منى علي", statement_document_subtitle(STATEMENT, "ar"))

    def test_the_paper_discloses_debt_no_movement_explains(self):
        """The screen says so; if the paper stayed silent the customer's own arithmetic would not reach the closing row."""
        data = dict(STATEMENT, unreconciled=15.0, current_debt_balance=115.0)
        self.assertIn("١٥٫٠٠", statement_document_subtitle(data, "ar"))


class StatementPdfEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        r = cls.c.post("/api/customers", headers=cls.h, json={
            "name_en": "Printed Customer", "name_ar": "عميل مطبوع", "phone": "01000000008", "address": "الإسماعيلية",
        })
        assert r.status_code == 200, r.text
        cls.customer_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_statement_downloads_as_a_pdf(self):
        r = self.c.get(f"/api/customers/{self.customer_id}/statement.pdf", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        self.assertIn("attachment", r.headers["content-disposition"])

    def test_the_statement_carries_the_identity_the_period_and_a_signature(self):
        """P2: a statement handed to a customer must say which pharmacy issued it, over what period, and be signed.

        The identity is the e-receipt's own block plus the phone, and the period is the span of the movements the
        paper lists when no dates were asked for - the customer has to be able to tell what he is holding.
        """
        import app.modules.customers.account_service as service
        seen = {}
        real = service.build_pdf_report

        def spy(title, subtitle, headers, rows, lang="ar", **extra):
            seen.update(extra)
            return real(title, subtitle, headers, rows, lang=lang, **extra)

        service.build_pdf_report = spy
        try:
            r = self.c.get(f"/api/customers/{self.customer_id}/statement.pdf", headers=self.h)
        finally:
            service.build_pdf_report = real
        self.assertEqual(r.status_code, 200, r.text[:200])
        identity = dict(seen.get("identity") or [])
        self.assertTrue(identity, "the statement printed no pharmacy identity")
        self.assertIn("التليفون", identity)
        # this customer has no movements and no period was asked for, so the paper says "up to today" rather than
        # printing no period at all; the shapes themselves are pinned in test_report_document_identity.py
        from app.core import clock
        from app.modules.customers.account_service import _st_date
        period = seen.get("period")
        self.assertEqual(period, (None, _st_date(clock.today().isoformat(), "ar")),
                         "an empty statement has to print the period it covers")

    def test_the_statement_opens_with_the_pharmacy_and_names_the_customer_below(self):
        """The pharmacy issues the statement, so its block prints first and the customer is named under it. Printing
        the customer above the issuer reads as if the customer had issued the paper."""
        import app.modules.customers.account_service as service
        seen = {}
        real = service.build_pdf_report

        def spy(title, subtitle, headers, rows, lang="ar", **extra):
            seen.update(extra, subtitle=subtitle)
            return real(title, subtitle, headers, rows, lang=lang, **extra)

        service.build_pdf_report = spy
        try:
            r = self.c.get(f"/api/customers/{self.customer_id}/statement.pdf", headers=self.h)
        finally:
            service.build_pdf_report = real
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertIs(seen.get("party_after_identity"), True,
                      "the statement has to put the identity above the customer line")
        self.assertIn("كشف حساب للعميل", seen.get("subtitle") or "",
                      f"the customer line has to say what the paper is: {seen.get('subtitle')!r}")

    def test_the_arabic_document_is_the_default(self):
        r = self.c.get(f"/api/customers/{self.customer_id}/statement.pdf", headers=self.h)
        self.assertGreater(len(r.content), 1000)

    def test_the_pdf_takes_the_shared_export_guard(self):
        """The route is an export like daily-closing and audit: it must compete for the same 10-per-60s budget."""
        export_guard.reset()
        for i in range(export_guard.burst):
            r = self.c.get(f"/api/customers/{self.customer_id}/statement.pdf", headers=self.h)
            self.assertEqual(200, r.status_code, f"export #{i + 1} within the burst must pass: {r.text[:120]}")
        over = self.c.get(f"/api/customers/{self.customer_id}/statement.pdf", headers=self.h)
        self.assertEqual(429, over.status_code, "the statement PDF is not rate limited like the other exports")
        self.assertIn("retry-after", {k.lower(): v for k, v in over.headers.items()})
        export_guard.reset()

    def test_an_unknown_customer_is_not_found(self):
        r = self.c.get("/api/customers/999999/statement.pdf", headers=self.h)
        self.assertEqual(r.status_code, 404, r.text[:200])


if __name__ == "__main__":
    unittest.main()
