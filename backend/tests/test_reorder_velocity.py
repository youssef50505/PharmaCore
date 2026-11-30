"""Reorder suggestions use recent sales: fast sellers get a bigger order, the old minimum-stock rule stays as the floor.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Sale, SaleItem, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ReorderVelocityTests(_Base):
    locals().update(_INHERITED)

    def make(self, barcode, stock, min_stock, sold_boxes=0, sold_unit="box", days_ago=5, status="completed"):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=15, min_stock=min_stock)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number="V1", expiry_date=clock.today() + timedelta(days=300),
                                 quantity=stock, initial_quantity=max(stock, 1), purchase_price=10, selling_price=15, status="active"))
            if sold_boxes:
                cashier = db.query(User).first().id
                sale = Sale(invoice_number=f"V-{barcode}", branch_id=self.branch_id, cashier_id=cashier, subtotal=0, total_amount=0,
                            status=status, created_at=clock.now() - timedelta(days=days_ago))
                db.add(sale)
                db.flush()
                db.add(SaleItem(sale_id=sale.id, medicine_id=m.id, medicine_name_en=barcode, quantity=sold_boxes, unit=sold_unit,
                                unit_price=15, line_total=0))
            db.commit()
            return m.id
        finally:
            db.close()

    def suggestion(self, mid):
        r = self.call("admin", "GET", "/api/inventory/overview")
        self.assertEqual(r.status_code, 200, r.text)
        return next((x for x in r.json()["reorder_suggestions"] if x["medicine_id"] == mid), None)

    def test_fast_seller_gets_a_bigger_order(self):
        mid = self.make("VEL-FAST", stock=2, min_stock=5, sold_boxes=90)  # 3 a day
        s = self.suggestion(mid)
        self.assertEqual(s["avg_daily_sales"], 3.0)
        self.assertEqual(s["days_of_cover"], 0.7)
        self.assertEqual(s["suggested_order_qty"], 88)  # 3 x 30 days - 2 in stock; the old rule gives 10

    def test_no_sales_keeps_the_old_rule(self):
        mid = self.make("VEL-NONE", stock=1, min_stock=20)
        s = self.suggestion(mid)
        self.assertEqual((s["avg_daily_sales"], s["days_of_cover"], s["suggested_order_qty"]), (0.0, None, 39))

    def test_old_sales_cancelled_and_tablet_lines_do_not_count(self):
        old = self.make("VEL-OLD", stock=0, min_stock=3, sold_boxes=300, days_ago=60)
        refunded = self.make("VEL-REF", stock=0, min_stock=3, sold_boxes=300, status="refunded")
        tabs = self.make("VEL-TAB", stock=0, min_stock=3, sold_boxes=300, sold_unit="tablet")
        for mid in (old, refunded, tabs):
            self.assertEqual(self.suggestion(mid)["avg_daily_sales"], 0.0)
            self.assertEqual(self.suggestion(mid)["suggested_order_qty"], 10)
