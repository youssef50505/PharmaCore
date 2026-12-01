"""The owner dashboard must count the loose tablets of an opened box.

A batch's stock is its whole boxes PLUS loose tablets (the codebase's own rule: _expiry_cost and
available_tablets both include them; serialize_medicine and the overview valuation already follow it). The
dashboard KPIs summed only MedicineBatch.quantity and kept only quantity > 0 batches: a loose-only batch was
invisible, the stock-units and inventory-value totals dropped the loose tablets, and a medicine whose stock
sits in opened boxes got a spurious low-stock alert. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class DashboardLooseTests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode, batches, min_stock=0, tablets=10, cost=100, sell=150):
        """batches: list of (quantity, loose_units). One box = 1 strip x `tablets` tablets, cost/sell per box."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=cost, selling_price=sell, min_stock=min_stock,
                         strips_per_box=1, tablets_per_strip=tablets)
            db.add(m)
            db.flush()
            for i, (qty, loose) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{barcode}-B{i}",
                                     expiry_date=clock.today() + timedelta(days=300),
                                     quantity=qty, loose_units=loose, initial_quantity=max(qty, 1),
                                     purchase_price=cost, selling_price=sell, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def summary(self):
        r = self.call("admin", "GET", "/api/dashboard/summary")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_loose_tablets_count_in_stock_units_and_value(self):
        before = self.summary()["kpis"]
        # 2 whole boxes + 7 loose tablets (10 a box) at 100 cost, plus a loose-only batch with 5 more
        self.make_med("DASH-LOOSE", [(2, 7), (0, 5)])
        after = self.summary()["kpis"]
        self.assertEqual(after["total_stock_units"] - before["total_stock_units"], 3)  # 2 boxes + 12 loose = 3.2, whole boxes down
        self.assertEqual(round(after["inventory_value_cost"] - before["inventory_value_cost"], 2), 320.0)  # 2 x 100 + 1.2 x 100

    def test_low_stock_counts_loose_tablets(self):
        before = self.summary()
        # 2 boxes + 7 loose = 27 tablets > min 2 boxes (20 tablets): NOT low; the loose-only batch is stock too
        ok_id = self.make_med("DASH-LOOSE-OK", [(2, 7)], min_stock=2)
        # 2 whole boxes, no loose = 20 tablets <= min 3 boxes (30 tablets): low
        low_id = self.make_med("DASH-LOOSE-LOW", [(2, 0)], min_stock=3)
        after = self.summary()
        self.assertEqual(after["kpis"]["low_stock_count"] - before["kpis"]["low_stock_count"], 1)
        alert_ids = {m["id"] for m in after["low_stock_alerts"]}
        before_alert_ids = {m["id"] for m in before["low_stock_alerts"]}
        self.assertIn(low_id, alert_ids | before_alert_ids)  # capped at 8: it may already have been listed
        self.assertNotIn(ok_id, alert_ids)
