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
