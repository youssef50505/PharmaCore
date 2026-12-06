"""One payment-method label table, on both sides, and every method on it.

A method reached a printed document through a map local to that document, and the maps disagreed: the shift slip
printed `bank_transfer` raw, the customer statement had no credit, the Arabic financial sheet spelled InstaPay one
way and the daily-closing sheet another, and an English sheet printed the stored key (`instapay`) because it had no
English labels at all. This file holds the two copies (Python for the exports, TypeScript for the screens) together
and makes a method that nobody labelled fail here instead of reaching a customer's paper.
"""
import io
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_paylabels_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.shared.payment_method_labels import (  # noqa: E402
    PAYMENT_METHODS,
    PAYMENT_METHOD_LABELS,
    payment_method_label,
)

TS_TABLE = Path(__file__).resolve().parents[2] / "frontend/src/shared/lib/paymentMethodLabels.ts"


def ts_rows():
    """(method, en, ar) for every row of the TypeScript table, read from its source: the two files cannot import
    each other, so the source is what a parity test can compare."""
    text = TS_TABLE.read_text(encoding="utf-8")
    rows = re.findall(r"^\s{2}(\w+): \{ en: '([^']*)', ar: '([^']*)' \},$", text, re.MULTILINE)
    return [(m, en, ar) for m, en, ar in rows]


class PaymentMethodTableTests(unittest.TestCase):
    def test_the_two_tables_hold_the_same_methods_with_the_same_labels(self):
        self.assertTrue(TS_TABLE.exists(), f"the app's label table moved: {TS_TABLE}")
        ts = {m: (en, ar) for m, en, ar in ts_rows()}
        self.assertEqual(sorted(ts), sorted(PAYMENT_METHOD_LABELS), "the two label tables list different methods")
        for method, (en, ar) in PAYMENT_METHOD_LABELS.items():
            self.assertEqual(ts[method], (en, ar), f"{method} reads differently on screen and on paper")

    def test_every_method_the_app_can_store_has_a_label(self):
        # The domains that store a method, read from their own constants so a method added to any of them lands here.
        from app.modules.customers.account_service import PAYMENT_METHODS as CUSTOMER_METHODS
        from app.modules.finance.finance_service import EXPENSE_PAYMENT_METHODS
        from app.modules.pos.sales_service import SALE_PAYMENT_METHODS

        domain = set(EXPENSE_PAYMENT_METHODS) | set(SALE_PAYMENT_METHODS) | set(CUSTOMER_METHODS)
        # a credit sale is stored as a method by the sales domain and written by the customer account ledger
        domain.add("credit")
        # an insurance claim's company share is written as a leg of the sale's own split (pos/sales_service)
        domain.add("insurance")
        missing = sorted(m for m in domain if m not in PAYMENT_METHOD_LABELS)
        self.assertEqual(missing, [], f"these stored methods have no label: {missing}")

    def test_the_table_and_the_domain_list_agree(self):
        self.assertEqual(sorted(PAYMENT_METHODS), sorted(PAYMENT_METHOD_LABELS))

    def test_no_payment_method_also_lives_in_the_sheet_value_map(self):
        # the export falls back to its general value map first for values that are not payments (a stock write-off
        # carries `internal` in the method column); a real method there would shadow the shared table
        from app.modules.analytics.report_export import _AR_VALUES

        shadowed = sorted(set(_AR_VALUES) & set(PAYMENT_METHOD_LABELS))
        self.assertEqual(shadowed, [], f"these methods are spelled in two places: {shadowed}")

    def test_an_unknown_method_is_printed_as_stored_rather_than_blank(self):
        self.assertEqual(payment_method_label("voucher"), "voucher")
        self.assertEqual(payment_method_label("voucher", ar=True), "voucher")
        self.assertEqual(payment_method_label(""), "")


class PaymentMethodOnTheDaySheetTests(unittest.TestCase):
    """The daily closing sheet is printed (PDF and Excel) and its method lines come from the same table."""

    DAY = {
        "day": "2026-12-04",
        "sales": {"invoices": 2, "gross": 200.0, "by_method": [{"method": "bank_transfer", "amount": 200.0}]},
        "returns": {"count": 0, "total": 0.0, "cash": 0.0, "by_method": []},
        "expenses": {"count": 0, "total": 0.0, "cash": 0.0, "supplier_payments_total": 0.0, "supplier_payments_cash": 0.0},
        "debt_collections": {"count": 0, "total": 0.0, "cash": 0.0},
        "claim_settlements": {"count": 0, "total": 0.0, "cash_into_drawer": 0.0},
        "net_sales": 200.0, "shifts": [],
        "reconciliation": {"closed_shifts": 0, "open_shifts": 0, "expected_cash": 0.0, "counted_cash": 0.0, "variance": 0.0,
                           "net_cash_recorded": 0.0, "cash_sales_outside_shifts": 0.0, "cash_expenses_outside_shifts": 0.0,
                           "claim_settlements_cash": 0.0, "cash_debt_collections": 0.0, "cash_delivery_remittances": 0.0,
                           "corrections": {"count": 0, "net_adjustment": 0.0}, "unexplained_variance": 0.0, "balanced": True},
    }

    def test_the_printed_day_sheet_names_the_method_in_the_sheet_s_language(self):
        from app.modules.pos.api.daily_closing import closing_export_rows

        english = [row[0] for row in closing_export_rows(self.DAY, False)]
        arabic = [row[0] for row in closing_export_rows(self.DAY, True)]
        self.assertIn("  Bank transfer", english)
        self.assertIn("  تحويل بنكي", arabic)
        self.assertNotIn("  bank_transfer", english)

    def test_the_day_sheet_s_arabic_map_is_the_shared_table_not_a_second_list(self):
        from app.modules.pos.daily_closing_service import AR_METHODS

        self.assertEqual(AR_METHODS, {m: PAYMENT_METHOD_LABELS[m][1] for m in PAYMENT_METHODS})


class PaymentMethodOnPaperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            b = Branch(name_en="Main", name_ar="الرئيسي", code="B1", is_main=True)
            db.add(b)
            db.flush()
            db.add(User(username="admin", full_name_en="O", full_name_ar="م", password_hash=hash_password("admin123"), role="admin", branch_id=b.id))
            db.add_all([
                Expense(branch_id=b.id, category="rent", description="Rent", amount=1000, expense_date=date(2026, 12, 1), payment_method="bank_transfer"),
                Expense(branch_id=b.id, category="utilities", description="Power", amount=200, expense_date=date(2026, 12, 2), payment_method="instapay"),
                Expense(branch_id=b.id, category="maintenance", description="Fridge", amount=50, expense_date=date(2026, 12, 3), payment_method="cash"),
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    def setUp(self):
        export_guard.reset()

    def methods(self, lang):
        r = self.c.get(f"/api/reports/export?report_type=financial&fmt=xlsx&lang={lang}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        ws = load_workbook(io.BytesIO(r.content)).active
        head = [c.value for c in ws[1]]
        col = head.index("Method" if lang == "en" else "الطريقة") + 1
        # the sheet ends with a TOTAL row and a note under it, neither of which is an expense line
        return [ws.cell(row=i, column=col).value for i in range(2, ws.max_row + 1)
                if re.match(r"\d{4}-\d{2}-\d{2}", str(ws.cell(row=i, column=1).value or ""))]

    def test_an_english_sheet_names_the_method_and_never_prints_the_stored_key(self):
        methods = self.methods("en")
        self.assertEqual(methods, ["Cash", "InstaPay", "Bank transfer"])  # newest first
        for raw in ("bank_transfer", "instapay", "cash"):
            self.assertNotIn(raw, methods)

    def test_an_arabic_sheet_names_the_method_in_arabic(self):
        self.assertEqual(self.methods("ar"), ["نقدي", "إنستاباي", "تحويل بنكي"])  # newest first


if __name__ == "__main__":
    unittest.main()
