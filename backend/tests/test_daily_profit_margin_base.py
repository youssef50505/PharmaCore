"""Daily profit export: the Margin % column divides profit by the sales it came from, not by the tax.

Profit is revenue net of tax less cost; the Sales column is money taken, tax included. The export divided one by
the other, so a sale of 2 boxes at 68.00 on a 14% invoice (155.04 taken, 136.00 of revenue, 32.00 profit) printed
20.6 % where the true margin is 23.5 %, and a day holding only a refund printed a gain on a loss. Issue #1458.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dpmargin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dpm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, User  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, build_sheet  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DailyProfitMarginBaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # a quiet window long before the seed data, so only these rows fall inside it
            cls.end = clock.today() - timedelta(days=400)
            cls.sale_day, cls.return_day = cls.end - timedelta(days=2), cls.end
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            m = Medicine(name_en="Margin 500", name_ar="هامش ٥٠٠", barcode="MG500", purchase_price=52.0,
                         selling_price=68.0, strips_per_box=1, tablets_per_strip=1, min_stock=0, is_active=True)
            db.add(m)
            db.flush()
            # 2 boxes at 68.00: 136.00 of revenue, 19.04 of VAT, 155.04 taken, 104.00 of cost
            s = Sale(invoice_number="MG-1", branch_id=b.id, cashier_id=u.id, subtotal=136.0, total_amount=155.04,
                     tax_amount=19.04, total_cost=104.0, status="completed", payment_method="cash",
                     created_at=datetime.combine(cls.sale_day, datetime.min.time()) + timedelta(hours=10))
            db.add(s)
            db.flush()
            item = SaleItem(sale_id=s.id, medicine_id=m.id, medicine_name_en=m.name_en, medicine_name_ar=m.name_ar,
                            quantity=2, unit="box", unit_price=68.0, unit_cost=52.0, line_total=136.0)
            db.add(item)
            db.flush()
            # one box comes back on a later day for 77.52: 68.00 of revenue and 9.52 of VAT
            ret = SaleReturn(sale_id=s.id, branch_id=b.id, user_id=u.id, refund_method="cash", refund_amount=77.52,
                             reason="qc", created_at=datetime.combine(cls.return_day, datetime.min.time()) + timedelta(hours=11))
            db.add(ret)
            db.flush()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=m.id, unit="box",
                                  unit_price=68.0, quantity=1, amount=77.52))
            db.commit()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _rows(self):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            req = ExportRequest(db=db, user=admin, ar=False, branch_id=None, month=None,
                                date_from=self.end - timedelta(days=6), date_to=self.end)
            return {r[0]: r for r in build_sheet("daily_profit", req).rows}

    def test_margin_divides_profit_by_the_revenue_it_came_from(self):
        row = self._rows()[self.sale_day.isoformat()]
        self.assertEqual(row[2], "155.04")  # the sales column still shows the money taken
        self.assertEqual(row[3], "32.00")
        self.assertEqual(row[4], "23.5")  # 32.00 of 136.00, not 32.00 of 155.04 (20.6)

    def test_total_margin_uses_the_period_revenue_after_the_return(self):
        total = self._rows()["TOTAL"]
        self.assertEqual(total[3], "16.00")
        self.assertEqual(total[4], "23.5")  # 16.00 of 68.00

    def test_a_day_that_only_refunded_shows_no_margin(self):
        # 68.00 of revenue and 52.00 of cost come back, so the day is a 16.00 loss with a negative base: a
        # percentage of a negative revenue is not a margin, and +23.5 % on a loss reads as a gain.
        row = self._rows()[self.return_day.isoformat()]
        self.assertEqual(row[3], "-16.00")
        self.assertEqual(row[4], "-")


if __name__ == "__main__":
    unittest.main()
