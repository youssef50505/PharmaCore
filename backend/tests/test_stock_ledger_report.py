"""Stock ledger report: opening, movements by kind and closing per medicine from the movement history, with the
quantity on the shelves and the difference when the period ends today. Isolated temporary SQLite database."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class StockLedgerReportTests(_Base):
    locals().update(_INHERITED)

    def build(self, tag, shelf=10, extra_unrecorded=0):
        """Movements: received 20 and sold 3 last month, sold 4 and disposed 1 this month; shelf = what the batch holds."""
        today = clock.today()
        first = today.replace(day=1)
        last_month = datetime.combine(first - timedelta(days=5), datetime.min.time())
        this_month = datetime.combine(first, datetime.min.time()) + timedelta(hours=9)
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=2, selling_price=5, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag, expiry_date=today + timedelta(days=300),
                              quantity=shelf, initial_quantity=20 + extra_unrecorded, purchase_price=2, selling_price=5, status="active")
            db.add(b)
            db.flush()
            for kind, q, when in (("purchase", 20, last_month), ("sale", -3, last_month), ("sale", -4, this_month), ("disposal", -1, this_month)):
                db.add(StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type=kind, quantity_change=q, created_at=when))
            db.commit()
            return m.id
        finally:
            db.close()

    def row(self, mid, **params):
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}&{qs}")
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()["rows"]
        return rows[0] if rows else None

    def test_this_month_has_opening_movements_and_closing(self):
        mid = self.build("SL1", shelf=12)  # 20 - 3 - 4 - 1 = 12 on the shelf
        r = self.row(mid)
        self.assertEqual((r["opening"], r["sold"], r["disposed"], r["received"], r["closing"]), (17, -4, -1, 0, 12))
        self.assertEqual((r["on_hand_now"], r["difference"]), (12, 0))

    def test_last_month_window_has_no_shelf_comparison(self):
        mid = self.build("SL2", shelf=12)
        first = clock.today().replace(day=1)
        r = self.row(mid, date_from=(first - timedelta(days=30)).isoformat(), date_to=(first - timedelta(days=1)).isoformat())
        self.assertEqual((r["opening"], r["received"], r["sold"], r["closing"]), (0, 20, -3, 17))
        self.assertNotIn("on_hand_now", r)

    def test_a_missing_movement_shows_as_a_difference(self):
        mid = self.build("SL3", shelf=15)  # the shelf holds 3 more than the history explains
        r = self.row(mid)
        self.assertEqual((r["closing"], r["on_hand_now"], r["difference"]), (12, 15, 3))

    def test_search_totals_paging_and_roles(self):
        self.build("SL4Zeta")
        res = self.call("admin", "GET", "/api/inventory/stock-ledger?q=SL4Zeta&limit=1").json()
        self.assertEqual((res["total"], len(res["rows"])), (1, 1))
        self.assertEqual(res["totals"]["closing"], res["rows"][0]["closing"])
        self.assertEqual(self.call("cashier", "GET", "/api/inventory/stock-ledger").status_code, 403)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/stock-ledger?date_from=2026-13-01").status_code, 422)

    def test_inverted_date_range_is_rejected(self):
        r = self.call("admin", "GET", "/api/inventory/stock-ledger?date_from=2026-02-10&date_to=2026-02-01")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "date_range_invalid", r.text)
