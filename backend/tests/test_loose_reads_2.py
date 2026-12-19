"""Two more loose-tablet blind spots: the branch deactivation guard and the product-movement report.

A branch whose only stock is the loose tablets of opened boxes passed the no-stock guard and could be
deactivated with stock on hand. A medicine holding only loose tablets was invisible to the slow-movers list,
and the stock value there priced whole boxes only. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class LooseReads2Tests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode, batches, min_stock=0, tablets=10, cost=100, sell=150, branch_id=None):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=cost, selling_price=sell, min_stock=min_stock,
                         strips_per_box=1, tablets_per_strip=tablets)
            db.add(m)
            db.flush()
            for i, (qty, loose) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=branch_id or self.branch_id, batch_number=f"{barcode}-B{i}",
                                     expiry_date=clock.today() + timedelta(days=300),
                                     quantity=qty, loose_units=loose, initial_quantity=max(qty, 1),
                                     purchase_price=cost, selling_price=sell, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def test_branch_with_only_loose_tablets_cannot_be_deactivated(self):
        db = SessionLocal()
        br = Branch(name_en="Loose Branch", name_ar="فرع أقراص", code="LZB")
        db.add(br)
        db.commit()
        bid = br.id
        db.close()
        self.make_med("GUARD-LOOSE", [(0, 5)], branch_id=bid)
        r = self.call("admin", "PATCH", f"/api/branches/{bid}", {"is_active": False})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "branch_has_stock")

    def test_branch_stock_refusal_counts_tablets_not_boxes_plus_loose(self):
        # 2 boxes of a 10-tablet pack plus 3 loose tablets is 23 tablets. Adding the boxes to the loose tablets
        # (the old rule) said 5, which is neither a box count nor a tablet count (#1630).
        db = SessionLocal()
        br = Branch(name_en="Mixed Branch", name_ar="فرع مختلط", code="MXB")
        db.add(br)
        db.commit()
        bid = br.id
        db.close()
        self.make_med("GUARD-MIX", [(2, 3)], branch_id=bid, tablets=10)
        r = self.call("admin", "PATCH", f"/api/branches/{bid}", {"is_active": False})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "branch_has_stock")
        self.assertIn("23", r.json().get("detail_ar") or r.json().get("detail") or "")

    def test_branch_with_empty_batches_can_be_deactivated(self):
        db = SessionLocal()
        br = Branch(name_en="Empty Branch", name_ar="فرع فاضي", code="EZB")
        db.add(br)
        db.commit()
        bid = br.id
        db.close()
        self.make_med("GUARD-EMPTY", [(0, 0)], branch_id=bid)
        r = self.call("admin", "PATCH", f"/api/branches/{bid}", {"is_active": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["is_active"])

    def test_slow_movers_lists_loose_only_medicine_with_pro_rata_value(self):
        # no sales for this medicine: it is slow-moving stock; 2 boxes + 7 loose of 10 at 100 cost
        mid = self.make_med("SLOW-LOOSE", [(2, 7)])
        r = self.call("admin", "GET", "/api/reports/product-movement?days=30")
        self.assertEqual(r.status_code, 200, r.text)
        slow = {row["medicine_id"]: row for row in r.json()["slow"]}
        self.assertIn(mid, slow)  # invisible before the fix: only loose tablets on hand
        self.assertEqual(slow[mid]["stock_boxes"], 2)  # whole boxes down
        self.assertEqual(slow[mid]["stock_cost_value"], 270.0)  # 2 x 100 + 0.7 x 100
