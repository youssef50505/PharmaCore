"""Daily closing: totals, returns on the day the money went back, drawer variance, cash outside shifts, owner only. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, Expense, Sale, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

DAY = "2020-03-10"


def at(h, m=0):
    return datetime(2020, 3, 10, h, m)


class DailyClosingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            cls.bid = br.id

            def sale(n, amount, method, when, status="completed"):
                s = Sale(invoice_number=f"DC-{n}", branch_id=br.id, cashier_id=admin.id, subtotal=amount, total_amount=amount,
                         payment_method=method, status=status, created_at=when)
                db.add(s)
                db.flush()
                return s

            sale(1, 100.10, "cash", at(10))
            sale(2, 50, "card", at(11))
            refunded = sale(3, 20, "cash", at(12), status="refunded")
            sale(4, 30, "cash", at(20))  # after the shift closed
            db.add(AuditLog(action="SALE_REFUNDED", entity_type="sale", entity_id=str(refunded.id), created_at=at(12, 30)))
            db.add(Expense(branch_id=br.id, category="utilities", description="electricity", amount=10, payment_method="cash",
                           expense_date=at(13).date(), created_at=at(13)))
            db.add(Expense(branch_id=br.id, category="other", description="card fee", amount=5, payment_method="card",
                           expense_date=at(13).date(), created_at=at(13)))
            db.add(Shift(branch_id=br.id, opened_by=admin.id, opened_at=at(9), opening_cash=200, closed_by=admin.id, closed_at=at(17),
                         expected_cash=290.10, counted_cash=285.10, difference=-5, status="closed", difference_reason="small change"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role="admin", extra=""):
        return self.c.get(f"/api/finance/daily-closing?day={DAY}{extra}", headers=self.h[role])

    def test_totals(self):
        d = self.get().json()
        self.assertEqual(d["sales"]["invoices"], 4)
        self.assertEqual(d["sales"]["gross"], 200.10)
        self.assertEqual({m["method"]: m["amount"] for m in d["sales"]["by_method"]}, {"cash": 150.10, "card": 50.0})
        self.assertEqual(d["returns"], {"count": 1, "total": 20.0, "cash": 20.0,
                                        # a plain cash return: nothing of it was an insurer share or cancelled debt
                                        "insurance": 0.0, "debt_cancelled": 0.0,
                                        "by_method": [{"method": "cash", "amount": 20.0}]})
        self.assertEqual(d["net_sales"], 180.10)
        self.assertEqual(d["expenses"]["total"], 15.0)
        self.assertEqual(d["expenses"]["cash"], 10.0)

    def test_drawer_variance_and_outside_shift_cash(self):
        r = self.get().json()["reconciliation"]
        self.assertEqual((r["expected_cash"], r["counted_cash"], r["variance"]), (290.10, 285.10, -5.0))
        self.assertEqual(r["cash_sales_outside_shifts"], 30.0)
        self.assertEqual(r["cash_expenses_outside_shifts"], 0.0)
        self.assertFalse(r["balanced"])
        s = self.get().json()["shifts"][0]
        self.assertEqual(s["difference"], -5.0)
        self.assertEqual(s["reason"], "small change")

    def test_empty_day_and_branch_filter(self):
        d = self.c.get("/api/finance/daily-closing?day=2019-01-01", headers=self.h["admin"]).json()
        self.assertEqual((d["sales"]["gross"], d["net_sales"], d["shifts"]), (0, 0, []))
        self.assertFalse(d["reconciliation"]["balanced"])
        self.assertEqual(self.get(extra="&branch_id=999").status_code, 400)

    def test_owner_only(self):
        self.assertEqual(self.get("cashier").status_code, 403)
        self.assertEqual(self.c.get(f"/api/finance/daily-closing/export?day={DAY}", headers=self.h["cashier"]).status_code, 403)

    def test_overnight_shift_covers_next_day_cash_without_repeating_drawer_count(self):
        from app.modules.pos.api.daily_closing import build_closing
        from datetime import date

        with SessionLocal() as db:
            uid = db.query(User.id).filter(User.username == "admin").scalar()
            overnight = Shift(branch_id=self.bid, opened_by=uid,
                              opened_at=datetime(2018, 1, 1, 22), opening_cash=100,
                              status="closed", closed_by=uid, closed_at=datetime(2018, 1, 2, 6),
                              expected_cash=110, counted_cash=110, difference=0)
            db.add(overnight)
            db.add(Sale(invoice_number="DC-OVERNIGHT", branch_id=self.bid, cashier_id=uid,
                        subtotal=10, total_amount=10, payment_method="cash", status="completed",
                        created_at=datetime(2018, 1, 2, 1)))
            db.add(Expense(branch_id=self.bid, category="other", description="Night bill", amount=2,
                           payment_method="cash", expense_date=date(2018, 1, 2), created_at=datetime(2018, 1, 2, 2)))
            db.flush()
            d = build_closing(db, date(2018, 1, 2), self.bid)
            self.assertEqual(d["reconciliation"]["cash_sales_outside_shifts"], 0)
            self.assertEqual(d["reconciliation"]["cash_expenses_outside_shifts"], 0)
            # Drawer counts stay on the shift-opening day, not repeated on each overlapping day.
            self.assertEqual(d["shifts"], [])
            db.rollback()

    def test_exports_arabic(self):
        pdf = self.c.get(f"/api/finance/daily-closing/export?day={DAY}&fmt=pdf&lang=ar", headers=self.h["admin"])
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        x = self.c.get(f"/api/finance/daily-closing/export?day={DAY}&fmt=xlsx&lang=ar", headers=self.h["admin"])
        ws = load_workbook(io.BytesIO(x.content)).active
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws["A1"].value, "البند")

    def test_xlsx_amounts_are_numbers_the_owner_can_sum(self):
        """Every amount cell is a real number with the money format, not text (Excel showed 'number stored as text' and SUM gave 0)."""
        x = self.c.get(f"/api/finance/daily-closing/export?day={DAY}&fmt=xlsx&lang=ar", headers=self.h["admin"])
        ws = load_workbook(io.BytesIO(x.content)).active
        amounts = [ws.cell(row=r, column=2) for r in range(2, ws.max_row + 1) if ws.cell(row=r, column=2).value not in (None, "")]
        self.assertTrue(amounts)
        for c in amounts:
            self.assertIsInstance(c.value, (int, float), f"B{c.row} is {c.value!r}")
            self.assertEqual(c.number_format, "#,##0.00")
        self.assertIsInstance(ws["C2"].value, (int, float))  # the invoice count


if __name__ == "__main__":
    unittest.main()
