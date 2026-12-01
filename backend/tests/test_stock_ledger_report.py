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

    def build_at(self, tag, moves, shelf=0):
        """One medicine whose movements sit at the exact datetimes given: (kind, signed_qty, naive local datetime)."""
        today = clock.today()
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=2, selling_price=5, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag, expiry_date=today + timedelta(days=300),
                              quantity=shelf, initial_quantity=shelf, purchase_price=2, selling_price=5, status="active")
            db.add(b)
            db.flush()
            for kind, q, when in moves:
                db.add(StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type=kind, quantity_change=q, created_at=when))
            db.commit()
            return m.id
        finally:
            db.close()

    def test_start_after_end_is_rejected(self):
        r = self.call("admin", "GET", "/api/inventory/stock-ledger?date_from=2026-10-10&date_to=2026-10-01")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "date_range_invalid")
        # the same inversion through the default end date (date_from alone, in the future)
        future = (clock.today() + timedelta(days=30)).isoformat()
        r2 = self.call("admin", "GET", f"/api/inventory/stock-ledger?date_from={future}")
        self.assertEqual(r2.status_code, 400, r2.text)

    def test_midnight_movements_belong_to_their_own_day(self):
        at = lambda d, h, mi, s: datetime(2026, 10, d, h, mi, s)  # noqa: E731
        mid = self.build_at("SLM1", [("sale", -1, at(5, 0, 0, 0)),      # first instant of Oct 5
                                     ("sale", -2, at(5, 23, 59, 59)),   # last instant of Oct 5
                                     ("sale", -4, at(6, 0, 0, 0))])     # first instant of Oct 6
        r5 = self.row(mid, date_from="2026-10-05", date_to="2026-10-05")
        self.assertEqual((r5["opening"], r5["sold"], r5["closing"]), (0, -3, -3))
        self.assertNotIn("on_hand_now", r5)  # a past period has no shelf comparison
        r6 = self.row(mid, date_from="2026-10-06", date_to="2026-10-06")
        self.assertEqual((r6["opening"], r6["sold"], r6["closing"]), (-3, -4, -7))

    def test_adjustments_keep_their_signs(self):
        at = datetime(2026, 10, 10, 12)
        mid = self.build_at("SLA1", [("adjustment_in", 7, at), ("adjustment_out", -2, at)])
        r = self.row(mid, date_from="2026-10-01", date_to="2026-10-31")
        self.assertEqual((r["adjusted"], r["closing"]), (5, 5))
        mid2 = self.build_at("SLA2", [("adjustment_out", -9, at)])  # counting down past zero stays negative
        r2 = self.row(mid2, date_from="2026-10-01", date_to="2026-10-31")
        self.assertEqual((r2["adjusted"], r2["closing"]), (-9, -9))

    def test_an_unknown_movement_kind_lands_in_other(self):
        mid = self.build_at("SLO1", [("legacy_import", 4, datetime(2026, 10, 10, 12))])
        r = self.row(mid, date_from="2026-10-01", date_to="2026-10-31")
        self.assertEqual((r["other"], r["closing"]), (4, 4))

    def test_a_multi_year_range_aggregates_everything(self):
        mid = self.build_at("SLY1", [("purchase", 10, datetime(2022, 3, 15, 9)),
                                     ("sale", -3, datetime(2026, 10, 10, 12))])
        r = self.row(mid, date_from="2021-01-01", date_to=(clock.today() - timedelta(days=1)).isoformat())
        self.assertEqual((r["opening"], r["received"], r["sold"], r["closing"]), (0, 10, -3, 7))

    def test_an_empty_result_is_zeroed_not_an_error(self):
        mid = self.build_at("SLE1", [])
        res = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}&date_from=2026-10-01&date_to=2026-10-31")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual((body["total"], body["rows"]), (0, []))
        self.assertTrue(all(v == 0 for v in body["totals"].values()))
        res2 = self.call("admin", "GET", "/api/inventory/stock-ledger?q=no-such-medicine-xyz")
        self.assertEqual(res2.json()["total"], 0)

    def test_paging_past_the_end_keeps_the_full_totals(self):
        mid = self.build("SLP1", shelf=12)
        res = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}&offset=500").json()
        self.assertEqual(res["rows"], [])
        self.assertEqual(res["totals"]["closing"], 12)
