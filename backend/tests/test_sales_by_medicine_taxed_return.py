"""The per-medicine report takes a returned line back at its revenue, not at the money the customer was handed.

A refund is tax-inclusive: 2 boxes at 68.00 on a 14% invoice is 155.04, and returning one box gives the customer
77.52 (68.00 plus 9.52 VAT). `SaleReturnItem.amount` holds that 77.52, while every revenue figure in the reports is
net of tax, so subtracting the amount as it stands takes the VAT off revenue a second time: the report reads 58.48
where the P&L and the ledger read 68.00, and profit is short by the same 9.52. Issue #1456.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medtax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medtax.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, User  # noqa: E402
from app.modules.analytics.reports_service import sales_by_medicine_report  # noqa: E402
from app.modules.finance.accounting import sale_effects, totals as acct_totals  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TaxedReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.end = clock.today() - timedelta(days=400)
            cls.day_sale, cls.day_return = cls.end - timedelta(days=2), cls.end
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            m = Medicine(name_en="Taxed 500", name_ar="تاكسد ٥٠٠", barcode="T500", purchase_price=52.0,
                         selling_price=68.0, strips_per_box=1, tablets_per_strip=1, min_stock=0, is_active=True)
            db.add(m)
            db.flush()
            cls.medicine_id = m.id
            # 2 boxes at 68.00: subtotal 136.00, VAT 14% 19.04, total 155.04, cost 104.00
            s = Sale(invoice_number="TX-1", branch_id=b.id, cashier_id=u.id, subtotal=136.0, total_amount=155.04,
                     tax_amount=19.04, total_cost=104.0, status="completed", payment_method="cash",
                     created_at=datetime.combine(cls.day_sale, datetime.min.time()) + timedelta(hours=10))
            db.add(s)
            db.flush()
            item = SaleItem(sale_id=s.id, medicine_id=m.id, medicine_name_en=m.name_en, medicine_name_ar=m.name_ar,
                            quantity=2, unit="box", unit_price=68.0, unit_cost=52.0, line_total=136.0)
            db.add(item)
            db.flush()
            # one box comes back the next day for 77.52: 68.00 of revenue and 9.52 of VAT
            ret = SaleReturn(sale_id=s.id, branch_id=b.id, user_id=u.id, refund_method="cash", refund_amount=77.52,
                             reason="qc", created_at=datetime.combine(cls.day_return, datetime.min.time()) + timedelta(hours=11))
            db.add(ret)
            db.flush()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=item.id, medicine_id=m.id, unit="box",
                                  unit_price=68.0, quantity=1, amount=77.52))
            db.commit()
            cls.admin = db.query(User).filter(User.username == "admin").first()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def report(self):
        with SessionLocal() as db:
            return sales_by_medicine_report(None, self.day_sale, self.end, db, self.admin)

    def ledger(self):
        with SessionLocal() as db:
            lo = datetime.combine(self.day_sale, datetime.min.time())
            hi = datetime.combine(self.end + timedelta(days=1), datetime.min.time())
            return acct_totals(sale_effects(db, lo, hi, None))

    def test_a_taxed_return_comes_off_revenue_without_its_vat(self):
        totals = self.report()["totals"]
        self.assertAlmostEqual(totals["revenue"], 68.00, places=2)
        self.assertAlmostEqual(totals["profit"], 16.00, places=2)

    def test_the_report_ties_to_the_ledger_for_the_same_window(self):
        totals = self.report()["totals"]
        t = self.ledger()
        self.assertAlmostEqual(totals["revenue"], float(t["revenue"]), places=2)
        self.assertAlmostEqual(totals["profit"], float(t["revenue"] - t["cogs"]), places=2)


if __name__ == "__main__":
    unittest.main()
