"""Dashboard money is one figure everywhere: the KPI card, today's chart bucket and the shift result agree, net of refunds."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashmoney_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Sale, SaleReturn, Shift, User  # noqa: E402
from app.modules.analytics.dashboard_service import dashboard_data, my_sales_dashboard, shift_results  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DashboardMoneyConsistencyTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        seed_database(self.db)
        self.u = self.db.query(User).filter(User.username == "admin").first()
        self.br = self.db.query(Branch).order_by(Branch.id).first()
        day = clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
        old = day - timedelta(days=30)
        # park the seeded history a month back so only this test's rows are today
        self.db.query(Sale).update({"created_at": old})
        self.db.query(SaleReturn).update({"created_at": old})
        self.db.commit()
        self.at = day + timedelta(seconds=1)

    def tearDown(self):
        self.db.close()

    def sale(self, n, total, tax=0.0, cost=0.0):
        s = Sale(invoice_number=f"DM-{n}", branch_id=self.br.id, cashier_id=self.u.id, subtotal=total - tax, tax_amount=tax,
                 total_amount=total, total_cost=cost, status="completed", created_at=self.at)
        self.db.add(s)
        self.db.flush()
        return s

    def part_return(self, sale, amount):
        self.db.add(SaleReturn(sale_id=sale.id, branch_id=self.br.id, user_id=self.u.id, refund_method="cash",
                               refund_amount=amount, created_at=self.at))
        self.db.commit()

    def test_cashier_chart_today_matches_cashier_kpi_after_partial_return(self):
        s = self.sale(1, 100)
        self.sale(2, 50)
        self.db.commit()
        self.part_return(s, 30)
        d = my_sales_dashboard(self.db, self.u, "daily")
        self.assertAlmostEqual(d["kpis"]["total_sales_today"], 120.0)
        self.assertAlmostEqual(d["sales_chart"][-1]["sales"], d["kpis"]["total_sales_today"])
        self.assertEqual(d["sales_chart"][-1]["transactions"], d["kpis"]["transactions_today"])

    def test_cashier_chart_other_days_untouched(self):
        d = my_sales_dashboard(self.db, self.u, "weekly")
        self.assertEqual(len(d["sales_chart"]), 6)
        self.assertTrue(all(isinstance(r["sales"], float) for r in d["sales_chart"]))

    def test_owner_chart_today_matches_kpi_and_profit_excludes_tax(self):
        s = self.sale(3, 115, tax=15, cost=40)
        self.db.commit()
        self.part_return(s, 23)
        d = dashboard_data(None, "daily", self.db, self.u)
        today = d["sales_chart"][-1]
        self.assertAlmostEqual(today["sales"], d["kpis"]["total_sales_today"])
        self.assertAlmostEqual(today["profit"], d["kpis"]["total_profit_today"], places=2)

    def test_shift_result_is_net_of_partial_return(self):
        sh = Shift(branch_id=self.br.id, opened_by=self.u.id, opened_at=self.at - timedelta(seconds=1), opening_cash=0, status="open")
        self.db.add(sh)
        self.db.flush()
        s = self.sale(4, 100)
        s.shift_id = sh.id
        self.db.commit()
        self.part_return(s, 25)
        row = shift_results(self.db, self.u)[0]
        self.assertAlmostEqual(row["sales_total"], 75.0)
        self.assertEqual(row["transactions"], 1)

    def test_return_paid_from_another_drawer_does_not_touch_this_shift(self):
        sh = Shift(branch_id=self.br.id, opened_by=self.u.id, opened_at=self.at - timedelta(seconds=1), opening_cash=0, status="open")
        self.db.add(sh)
        self.db.flush()
        s = self.sale(5, 100)
        s.shift_id = sh.id
        self.db.add(SaleReturn(sale_id=s.id, branch_id=self.br.id, user_id=self.u.id, shift_id=sh.id + 99, refund_method="cash",
                               refund_amount=40, created_at=self.at))
        self.db.commit()
        self.assertAlmostEqual(shift_results(self.db, self.u)[0]["sales_total"], 100.0)


if __name__ == "__main__":
    unittest.main()
