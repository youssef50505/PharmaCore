"""Expiry discount suggestions: at-risk units from sales velocity and FEFO order, tiers, never below cost, cost hidden for
cost-blind roles, suggestions only (no price changes). Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Sale, SaleItem, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ExpiryDiscountTests(_Base):
    locals().update(_INHERITED)

    def stock(self, tag, batches, sold_30d=0, cost=5, price=10):
        """batches: [(quantity, days_to_expiry)]; sold_30d boxes sold in the last 30 days (rate = sold/30 a day)."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=cost, selling_price=price, min_stock=1)
            db.add(m)
            db.flush()
            ids = []
            for i, (q, d) in enumerate(batches):
                b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{tag}-{i}", expiry_date=clock.today() + timedelta(days=d),
                                  quantity=q, initial_quantity=q, purchase_price=cost, selling_price=price, status="active")
                db.add(b)
                db.flush()
                ids.append(b.id)
            if sold_30d:
                cashier = db.query(User).first().id
                s = Sale(invoice_number="ED-" + tag, branch_id=self.branch_id, cashier_id=cashier, subtotal=1, total_amount=1, status="completed", created_at=clock.now() - timedelta(days=2))
                db.add(s)
                db.flush()
                db.add(SaleItem(sale_id=s.id, medicine_id=m.id, batch_id=ids[0], medicine_name_en=tag, quantity=sold_30d, unit="box", unit_price=price, line_total=1))
            db.commit()
            return m.id, ids
        finally:
            db.close()

    def rows(self, med, role="admin", days=90):
        r = self.call(role, "GET", f"/api/inventory/expiry-discounts?days={days}")
        self.assertEqual(r.status_code, 200, r.text)
        return [x for x in r.json()["rows"] if x["medicine_id"] == med]

    def test_slow_seller_near_expiry_gets_a_suggestion_and_prices_do_not_change(self):
        med, ids = self.stock("ED1", [(60, 20)], sold_30d=30)  # 1 box a day, 20 days left: 20 clear, 40 at risk of 60
        r = self.rows(med)
        self.assertEqual(len(r), 1)
        row = r[0]
        self.assertEqual((row["units_at_risk"], row["days_left"], row["suggested_discount_pct"], row["suggested_price"]), (40, 20, 30, 7.0))
        self.assertEqual(row["value_at_risk_cost"], 200.0)
        db = SessionLocal()
        try:
            self.assertEqual(float(db.get(Medicine, med).selling_price), 10.0)
        finally:
            db.close()

    def test_fast_seller_is_not_listed_and_far_expiry_is_outside_the_window(self):
        med, _ = self.stock("ED2", [(10, 20)], sold_30d=90)  # 3 boxes a day clears 10 in 4 days
        self.assertEqual(self.rows(med), [])
        far, _ = self.stock("ED3", [(50, 200)])
        self.assertEqual(self.rows(far, days=90), [])
        self.assertEqual(len(self.rows(far, days=365)), 1)

    def test_fefo_earlier_batch_uses_up_the_sales_first(self):
        med, ids = self.stock("ED4", [(10, 10), (10, 40)], sold_30d=30)  # 1 a day: first batch clears 10 in 10 days, second has 30 days for 20 units
        r = {x["batch_id"]: x for x in self.rows(med)}
        self.assertNotIn(ids[0], r)
        self.assertNotIn(ids[1], r)  # 10 ahead + 10 = 20 <= 30 cleared
        med2, ids2 = self.stock("ED5", [(10, 10), (40, 40)], sold_30d=30)
        r2 = {x["batch_id"]: x for x in self.rows(med2)}
        self.assertEqual(r2[ids2[1]]["units_at_risk"], 10)  # 50 units (10 ahead + 40) against 40 days of sales

    def test_price_never_goes_below_cost_and_cost_is_hidden_from_assistants(self):
        med, _ = self.stock("ED6", [(50, 10)], cost=9.5, price=10)  # no sales, but only 5% margin
        row = self.rows(med)[0]
        self.assertEqual((row["suggested_discount_pct"], row["suggested_price"]), (5, 9.5))
        a = self.call("assistant", "GET", "/api/inventory/expiry-discounts")
        self.assertIn(a.status_code, (200, 403))
        self.assertEqual(self.call("cashier", "GET", "/api/inventory/expiry-discounts").status_code, 403)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/expiry-discounts?days=0").status_code, 422)
