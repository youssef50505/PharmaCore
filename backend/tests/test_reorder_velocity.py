"""Reorder suggestions use recent sales: fast sellers get a bigger order, the old minimum-stock rule stays as the floor.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Sale, SaleItem, Supplier, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ReorderVelocityTests(_Base):
    locals().update(_INHERITED)

    def make(self, barcode, stock, min_stock, sold_boxes=0, sold_unit="box", days_ago=5, status="completed", strips=1, tablets=1):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=15, min_stock=min_stock,
                         strips_per_box=strips, tablets_per_strip=tablets)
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

    def test_supplier_lead_time_extends_the_cover_window(self):
        mid = self.make("VEL-LEAD", stock=2, min_stock=5, sold_boxes=30)  # 1 box a day
        db = SessionLocal()
        try:
            sup = Supplier(name_en="LeadS", name_ar="مورد", is_active=True)
            db.add(sup)
            db.commit()
            sup_id = sup.id
        finally:
            db.close()
        r = self.call("admin", "PUT", f"/api/suppliers/{sup_id}/prices",
                      {"prices": [{"medicine_id": mid, "unit_price": 9, "lead_days": 7, "min_order_qty": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        s = self.suggestion(mid)
        # the shelf must last the 7 lead days too: 1 x (30 + 7) - 2 in stock = 35, not 28
        self.assertEqual((s["best_lead_days"], s["cover_target_days"], s["suggested_order_qty"]), (7, 37, 35))

    def test_no_quote_keeps_the_plain_cover_window(self):
        mid = self.make("VEL-NOLEAD", stock=2, min_stock=5, sold_boxes=30)  # 1 box a day, no price list
        s = self.suggestion(mid)
        self.assertEqual((s["cover_target_days"], s["suggested_order_qty"]), (30, 28))

    def _open_po(self, mid, qty, tag):
        db = SessionLocal()
        try:
            sup = Supplier(name_en=f"S-{tag}", name_ar="مورد", is_active=True)
            db.add(sup)
            db.commit()
            sup_id = sup.id
        finally:
            db.close()
        r = self.call("admin", "POST", "/api/purchases",
                      {"supplier_id": sup_id, "branch_id": self.branch_id,
                       "items": [{"medicine_id": mid, "quantity_ordered": qty, "unit_cost": 10}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_open_order_shrinks_the_suggestion(self):
        mid = self.make("VEL-PO", stock=2, min_stock=5)  # raw need is twice the minimum: 10 - 2 = 8
        self._open_po(mid, 6, "a")
        s = self.suggestion(mid)
        self.assertEqual((s["on_order_qty"], s["suggested_order_qty"]), (6, 2))  # 8 - 6 already coming

    def test_covered_by_open_order_suggests_zero_but_stays_listed(self):
        mid = self.make("VEL-PO2", stock=2, min_stock=5)
        self._open_po(mid, 50, "b")
        s = self.suggestion(mid)
        self.assertIsNotNone(s, "still under its minimum, so the row stays visible")
        self.assertEqual((s["on_order_qty"], s["suggested_order_qty"], s["estimated_cost"]), (50, 0, 0.0))

    def test_received_order_does_not_count(self):
        mid = self.make("VEL-PO3", stock=2, min_stock=10)  # stays low even after the goods land
        po_id = self._open_po(mid, 6, "c")
        item = next(p for p in self.call("admin", "GET", "/api/purchases?limit=200").json() if p["id"] == po_id)["items"][0]
        r = self.call("admin", "POST", f"/api/purchases/{po_id}/receive",
                      {"items": [{"item_id": item["id"], "quantity_received": 6, "batch_number": "VPO3",
                                  "expiry_date": (clock.today() + timedelta(days=300)).isoformat()}]})
        self.assertEqual(r.status_code, 200, r.text)
        s = self.suggestion(mid)  # stock is now 8 boxes and nothing is on the way: need is 2*10 - 8 = 12
        self.assertEqual((s["on_order_qty"], s["suggested_order_qty"]), (0, 12))

    def test_supplier_minimum_order_prices_the_real_order_without_inflating_the_suggestion(self):
        mid = self.make("VEL-MOQ", stock=2, min_stock=5)  # raw need is twice the minimum: 10 - 2 = 8
        db = SessionLocal()
        try:
            sup = Supplier(name_en="MoqS", name_ar="مورد", is_active=True)
            db.add(sup)
            db.commit()
            sup_id = sup.id
        finally:
            db.close()
        r = self.call("admin", "PUT", f"/api/suppliers/{sup_id}/prices",
                      {"prices": [{"medicine_id": mid, "unit_price": 9, "lead_days": 0, "min_order_qty": 25}]})
        self.assertEqual(r.status_code, 200, r.text)
        s = self.suggestion(mid)
        # the suggestion stays the need (8); the supplier will only ship 25, and the estimate prices that
        self.assertEqual((s["suggested_order_qty"], s["best_min_order_qty"], s["estimated_cost_best"]), (8, 25, 225.0))

    def test_no_sales_keeps_the_old_rule(self):
        mid = self.make("VEL-NONE", stock=1, min_stock=20)
        s = self.suggestion(mid)
        self.assertEqual((s["avg_daily_sales"], s["days_of_cover"], s["suggested_order_qty"]), (0.0, None, 39))

    def test_old_and_cancelled_sales_do_not_count(self):
        old = self.make("VEL-OLD", stock=0, min_stock=3, sold_boxes=300, days_ago=60)
        refunded = self.make("VEL-REF", stock=0, min_stock=3, sold_boxes=300, status="refunded")
        for mid in (old, refunded):
            self.assertEqual(self.suggestion(mid)["avg_daily_sales"], 0.0)
            # twice the minimum of 3, and no invented floor of 10 on top of it (#1868)
            self.assertEqual(self.suggestion(mid)["suggested_order_qty"], 6)

    def test_strip_and_tablet_sales_count_as_a_share_of_a_box(self):
        # 3 strips x 10 tablets = 30 tablets a box; 900 tablets sold in the window = 30 boxes = 1 a day
        mid = self.make("VEL-STRIP", stock=2, min_stock=5, sold_boxes=900, sold_unit="tablet", strips=3, tablets=10)
        s = self.suggestion(mid)
        self.assertEqual(s["avg_daily_sales"], 1.0)
        self.assertEqual(s["days_of_cover"], 2.0)
        self.assertEqual(s["suggested_order_qty"], 28)  # 1 x 30 days - 2 in stock; the old rule gives 10

    def test_boxes_and_strips_of_one_medicine_add_up(self):
        mid = self.make("VEL-MIX", stock=0, min_stock=3, sold_boxes=30, strips=3, tablets=10)  # 30 boxes
        db = SessionLocal()
        try:
            sale = db.query(Sale).filter(Sale.invoice_number == "V-VEL-MIX").first()
            db.add(SaleItem(sale_id=sale.id, medicine_id=mid, medicine_name_en="x", quantity=150, unit="tablet", unit_price=1, line_total=0))
            db.commit()  # 150 tablets = 5 more boxes
        finally:
            db.close()
        self.assertEqual(self.suggestion(mid)["avg_daily_sales"], round(35 / 30, 2))
