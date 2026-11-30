"""Every applied stock count is recorded as a session with lines (system, counted, variance, reason), visible in a
variance report, scoped to the branch, with the cost figures hidden from roles that cannot see profit.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement, StocktakeSession  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class StocktakeSessionTests(_Base):
    locals().update(_INHERITED)

    def batches(self, tag, quantities):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=4, selling_price=9, min_stock=1)
            db.add(m)
            db.flush()
            ids = []
            for i, q in enumerate(quantities):
                b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{tag}-{i}", expiry_date=clock.today() + timedelta(days=200 + i),
                                  quantity=q, initial_quantity=max(q, 1), purchase_price=4, selling_price=9, status="active")
                db.add(b)
                db.flush()
                ids.append(b.id)
            db.commit()
            return ids
        finally:
            db.close()

    def count(self, rows, role="admin"):
        return self.call(role, "POST", "/api/inventory/stocktake",
                         [{"batch_id": b, "physical_quantity": q, "reason": r} for b, q, r in rows])

    def test_count_creates_a_session_with_lines_and_totals(self):
        a, b, c = self.batches("ST-A", [10, 5, 7])
        r = self.count([(a, 8, "broken"), (b, 5, "ok"), (c, 9, "found")])
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["session_id"]
        s = self.call("admin", "GET", f"/api/inventory/stocktakes/{sid}").json()
        self.assertEqual((s["lines_counted"], s["lines_with_variance"], s["variance_units"], s["variance_value"]), (3, 2, 0, 0.0))
        by = {ln["batch_id"]: ln for ln in s["lines"]}
        self.assertEqual((by[a]["system_quantity"], by[a]["counted_quantity"], by[a]["variance"], by[a]["variance_value"]), (10, 8, -2, -8.0))
        self.assertEqual((by[c]["variance"], by[c]["reason"]), (2, "found"))
        self.assertEqual(by[b]["variance"], 0)
        self.assertEqual(s["lines"][-1]["variance"], 0)  # lines with a difference come first
        db = SessionLocal()
        try:
            mv = db.query(StockMovement).filter(StockMovement.reference_type == "STOCKTAKE", StockMovement.reference_id == sid).count()
        finally:
            db.close()
        self.assertEqual(mv, 2)

    def test_list_is_newest_first_and_paged(self):
        a, = self.batches("ST-L", [3])
        first = self.count([(a, 2, "x")]).json()["session_id"]
        second = self.count([(a, 1, "y")]).json()["session_id"]
        r = self.call("admin", "GET", "/api/inventory/stocktakes?limit=1")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["id"] for x in r.json()], [second])
        self.assertGreaterEqual(int(r.headers["X-Total-Count"]), 2)
        self.assertGreater(second, first)

    def test_bad_count_leaves_no_session(self):
        a, = self.batches("ST-B", [3])
        db = SessionLocal()
        try:
            before = db.query(StocktakeSession).count()
        finally:
            db.close()
        r = self.count([(a, 1, "x"), (999999, 1, "x")])
        self.assertEqual(r.status_code, 404)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(StocktakeSession).count(), before)
        finally:
            db.close()
        self.assertEqual(self.call("admin", "GET", "/api/inventory/stocktakes/999999").status_code, 404)

    def test_cashier_cannot_read_or_apply(self):
        self.assertIn(self.call("cashier", "GET", "/api/inventory/stocktakes").status_code, (401, 403))
        self.assertIn(self.count([(1, 1, "x")], role="cashier").status_code, (401, 403))
