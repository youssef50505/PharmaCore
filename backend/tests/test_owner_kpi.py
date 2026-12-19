"""Owner KPI: today vs yesterday vs same day last week, payment split, top staff, shift variance. Owner only, read only."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_kpi_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'kpi.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale, SaleItem, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock
from support import login_headers  # noqa: E402


def sale(db, n, user, when, total, method="cash", status="completed"):
    db.add(Sale(invoice_number=f"K-{n}", branch_id=user.branch_id, cashier_id=user.id, subtotal=total, total_amount=total,
                total_cost=total * 0.6, amount_paid=total, payment_method=method, status=status, created_at=when))


class OwnerKpiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            cash = db.query(User).filter(User.username == "cashier").first()
            ph = db.query(User).filter(User.username == "pharmacist").first()
            cls.cash_id = cash.id
            now = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            sale(db, 1, cash, now, 100, "cash")
            sale(db, 2, cash, now, 50, "card")
            sale(db, 3, ph, now, 250, "cash")
            sale(db, 4, ph, now, 999, "cash", status="refunded")   # not counted
            sale(db, 5, cash, now - timedelta(days=1), 200, "cash")  # yesterday
            sale(db, 6, cash, now - timedelta(days=7), 80, "card")   # same day last week
            admin = db.query(User).filter(User.role == "admin").first()
            db.add(Shift(branch_id=admin.branch_id, opened_by=admin.id, opened_at=now - timedelta(hours=8), opening_cash=100,
                         closed_by=admin.id, closed_at=now - timedelta(hours=1), expected_cash=500, counted_cash=490, difference=-10, status="closed"))
            db.add(Shift(branch_id=admin.branch_id, opened_by=admin.id, opened_at=now - timedelta(days=1), opening_cash=100,
                         closed_by=admin.id, closed_at=now - timedelta(days=1, hours=-6), expected_cash=300, counted_cash=305, difference=5, status="closed"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_numbers(self):
        r = self.c.get("/api/kpi/owner", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["today"]["revenue"], 400.0)
        self.assertEqual(d["today"]["invoices"], 3)
        self.assertEqual(d["today"]["avg_ticket"], 133.33)
        self.assertEqual(d["yesterday"]["revenue"], 200.0)
        self.assertEqual(d["last_week"]["revenue"], 80.0)
        self.assertEqual(d["vs_yesterday_pct"], 100.0)
        self.assertEqual(d["vs_last_week_pct"], 400.0)
        self.assertEqual(d["payment_split"]["cash"], 350.0)
        self.assertEqual(d["payment_split"]["card"], 50.0)
        self.assertEqual(d["payment_split"]["cash_pct"], 87.5)
        top = d["top_staff"]
        self.assertEqual(top[0]["total"], 250.0)  # pharmacist
        self.assertEqual(top[1]["user_id"], self.cash_id)
        self.assertEqual(top[1]["total"], 150.0)
        sv = d["shift_variance"]
        self.assertEqual(sv["closed_shifts"], 2)
        self.assertEqual(sv["net_difference"], -5.0)
        self.assertEqual(sv["shifts_with_difference"], 2)
        self.assertEqual(sv["worst_difference"], -10.0)

    def test_trend_and_refunds(self):
        d = self.c.get("/api/kpi/owner", headers=self.h["admin"]).json()
        trend = d["trend"]
        self.assertEqual(len(trend), 7)
        self.assertEqual(trend[-1]["revenue"], 400.0)       # today is the last point
        self.assertEqual(trend[-2]["revenue"], 200.0)       # yesterday
        self.assertEqual(trend[0]["revenue"], 0.0)          # 6 days ago; the 80 sale is 7 days ago, outside the window
        self.assertEqual(d["refunds"]["today_count"], 1)
        self.assertEqual(d["refunds"]["today_amount"], 999.0)

    def test_refunds_count_on_the_refund_day(self):
        """A refund counts on the day it was made, not the sale day (accounting rule): an invoice created
        yesterday but refunded today shows in today's refunds card."""
        from app.models import Medicine, StockMovement
        before = self.c.get("/api/kpi/owner", headers=self.h["admin"]).json()["refunds"]
        db = SessionLocal()
        try:
            ph = db.query(User).filter(User.username == "pharmacist").first()
            med = db.query(Medicine).first()
            now = clock.now().replace(hour=13, minute=0, second=0, microsecond=0)
            s = Sale(invoice_number="K-R1", branch_id=ph.branch_id, cashier_id=ph.id, subtotal=70, total_amount=70,
                     total_cost=42, amount_paid=70, payment_method="cash", status="refunded",
                     created_at=now - timedelta(days=1))
            db.add(s)
            db.flush()
            mv = StockMovement(medicine_id=med.id, branch_id=ph.branch_id, movement_type="refund",
                               quantity_change=1, unit_cost=42, reference_type="REFUND", reference_id=s.id,
                               reason="Authorized refund of K-R1", user_id=ph.id, created_at=now)
            db.add(mv)
            db.commit()
            after = self.c.get("/api/kpi/owner", headers=self.h["admin"]).json()["refunds"]
            # the class shares one database: take the fixture back out so later tests keep their pinned numbers
            db.delete(mv)
            db.delete(s)
            db.commit()
        finally:
            db.close()
        self.assertEqual(after["today_count"] - before["today_count"], 1)
        self.assertAlmostEqual(after["today_amount"] - before["today_amount"], 70.0, places=2)
        self.assertEqual(after["week_count"] - before["week_count"], 1)

    def test_an_invoice_paid_back_in_two_instalments_shows_on_both_days(self):
        """A 300 invoice paid back as 150 yesterday and 150 today is two refunds on two days, and the card says so.

        The card used to count whole-invoice refunds only, keyed on the invoice's first REFUND stock movement with
        the sale day as its fallback. An invoice settled through returns has no such movement, so its 300 was booked
        on the sale day, five days before any money moved, and the day the drawer actually paid 150 out showed zero.
        Accounting books each return on its own day; the card reads that same rule now.
        """
        from app.models import SaleReturn
        before = self.c.get("/api/kpi/owner", headers=self.h["admin"]).json()["refunds"]
        db = SessionLocal()
        try:
            ph = db.query(User).filter(User.username == "pharmacist").first()
            now = clock.now().replace(hour=13, minute=0, second=0, microsecond=0)
            s = Sale(invoice_number="K-R2", branch_id=ph.branch_id, cashier_id=ph.id, subtotal=300, total_amount=300,
                     total_cost=180, amount_paid=300, payment_method="cash", status="refunded",
                     created_at=now - timedelta(days=5))
            db.add(s)
            db.flush()
            db.add_all([
                SaleReturn(sale_id=s.id, branch_id=ph.branch_id, user_id=ph.id, refund_amount=150,
                           refund_method="cash", created_at=now - timedelta(days=1)),
                SaleReturn(sale_id=s.id, branch_id=ph.branch_id, user_id=ph.id, refund_amount=150,
                           refund_method="cash", created_at=now),
            ])
            db.commit()
            after = self.c.get("/api/kpi/owner", headers=self.h["admin"]).json()["refunds"]
            db.query(SaleReturn).filter(SaleReturn.sale_id == s.id).delete()
            db.delete(s)
            db.commit()
        finally:
            db.close()
        self.assertEqual(after["today_count"] - before["today_count"], 1)
        self.assertAlmostEqual(after["today_amount"] - before["today_amount"], 150.0, places=2)
        self.assertEqual(after["week_count"] - before["week_count"], 2)

    def test_zero_baseline_has_no_percent(self):
        from app.models import Branch
        db = SessionLocal()
        try:  # a real branch with no sales: zero baseline, not an unknown branch
            b = Branch(name_en="Empty", name_ar="فارغ", code="EMPTY-KPI")
            db.add(b)
            db.commit()
            empty_id = b.id
        finally:
            db.close()
        r = self.c.get("/api/kpi/owner", params={"branch_id": empty_id}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["vs_yesterday_pct"])
        self.assertEqual(r.json()["today"]["revenue"], 0)

    def test_owner_only(self):
        self.assertEqual(self.c.get("/api/kpi/owner", headers=self.h["cashier"]).status_code, 403)


if __name__ == "__main__":
    unittest.main()
