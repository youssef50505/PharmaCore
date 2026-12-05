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
                db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type=kind, quantity_change=q, created_at=when))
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

    def mk(self, tag, moves=(), shelf=None, branch_id=None):
        """One medicine with a custom movement list this month; shelf = optional batch quantity."""
        today = clock.today()
        in_month = datetime.combine(today.replace(day=1), datetime.min.time()) + timedelta(hours=9)
        bid = branch_id or self.branch_id
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=2, selling_price=5, min_stock=1)
            db.add(m)
            db.flush()
            batch_id = None
            if shelf is not None:
                b = MedicineBatch(medicine_id=m.id, branch_id=bid, batch_number=tag, expiry_date=today + timedelta(days=300),
                                  quantity=shelf, initial_quantity=shelf, purchase_price=2, selling_price=5, status="active")
                db.add(b)
                db.flush()
                batch_id = b.id
            for kind, q in moves:
                db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=batch_id, branch_id=bid, movement_type=kind, quantity_change=q, created_at=in_month))
            db.commit()
            return m.id
        finally:
            db.close()

    def maadi_id(self):
        from app.models import Branch
        db = SessionLocal()
        try:
            return db.query(Branch).filter(Branch.code == "BR-MAD-02").one().id
        finally:
            db.close()

    def test_every_movement_kind_lands_in_its_bucket_and_unknown_kinds_in_other(self):
        mid = self.mk("SLK", moves=[("refund", 6), ("return_supplier", -2), ("stocktake", 1),
                                    ("adjustment_in", 5), ("adjustment_out", -3),
                                    ("transfer_in", 4), ("transfer_out", -7), ("disposal", -1),
                                    ("legacy_import", 9)])
        r = self.row(mid)
        self.assertEqual((r["customer_returned"], r["supplier_returned"], r["counted"]), (6, -2, 1))
        self.assertEqual((r["adjusted"], r["transferred_in"], r["transferred_out"]), (2, 4, -7))
        self.assertEqual((r["disposed"], r["other"], r["received"], r["sold"]), (-1, 9, 0, 0))
        self.assertEqual(r["closing"], 12)  # 6 - 2 + 1 + 2 + 4 - 7 - 1 + 9

    def test_branch_filter_isolates_movements_and_shelf_per_branch(self):
        maadi = self.maadi_id()
        mid = self.mk("SLB", moves=[("purchase", 10), ("sale", -3)], shelf=10)
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=mid, branch_id=maadi, batch_number="SLB-M", expiry_date=clock.today() + timedelta(days=300),
                              quantity=4, initial_quantity=4, purchase_price=2, selling_price=5, status="active")
            db.add(b)
            db.flush()
            when = datetime.combine(clock.today().replace(day=1), datetime.min.time()) + timedelta(hours=9)
            for kind, q in (("purchase", 7), ("sale", -1)):
                db.add(StockMovement(units_per_box=1, medicine_id=mid, batch_id=b.id, branch_id=maadi, movement_type=kind, quantity_change=q, created_at=when))
            db.commit()
        finally:
            db.close()
        both = self.row(mid)
        self.assertEqual((both["received"], both["sold"], both["closing"], both["on_hand_now"], both["difference"]), (17, -4, 13, 14, 1))
        main = self.row(mid, branch_id=self.branch_id)
        self.assertEqual((main["received"], main["sold"], main["closing"], main["on_hand_now"]), (10, -3, 7, 10))
        mad = self.row(mid, branch_id=maadi)
        self.assertEqual((mad["received"], mad["sold"], mad["closing"], mad["on_hand_now"]), (7, -1, 6, 4))

    def test_branch_staff_only_see_their_own_branch(self):
        maadi = self.maadi_id()
        mid = self.mk("SLS", moves=[("purchase", 10)], shelf=10)
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=mid, branch_id=maadi, batch_number="SLS-M", expiry_date=clock.today() + timedelta(days=300),
                              quantity=4, initial_quantity=4, purchase_price=2, selling_price=5, status="active")
            db.add(b)
            db.flush()
            db.add(StockMovement(units_per_box=1, medicine_id=mid, batch_id=b.id, branch_id=maadi, movement_type="purchase", quantity_change=4,
                                 created_at=datetime.combine(clock.today().replace(day=1), datetime.min.time()) + timedelta(hours=9)))
            db.commit()
        finally:
            db.close()
        login = self.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
        self.assertEqual(login.status_code, 200, login.text)
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        r = self.c.get(f"/api/inventory/stock-ledger?medicine_id={mid}", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()["rows"][0]
        self.assertEqual((row["received"], row["closing"], row["on_hand_now"]), (4, 4, 4))  # Maadi only, not the main-branch 10
        self.assertEqual(r.json()["branch_id"], maadi)

    def test_default_period_is_month_to_date(self):
        mid = self.build("SLD", shelf=12)
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}").json()
        today = clock.today()
        self.assertEqual(r["date_from"], today.replace(day=1).isoformat())
        self.assertEqual(r["date_to"], today.isoformat())

    def test_shelf_stock_without_any_movement_history_still_lists_the_medicine(self):
        mid = self.mk("SLN", moves=(), shelf=7)  # loaded straight onto the shelf, no movement rows
        r = self.row(mid)
        self.assertEqual((r["opening"], r["closing"], r["on_hand_now"], r["difference"]), (0, 0, 7, 7))

    def test_medicine_with_no_activity_is_not_listed(self):
        mid = self.mk("SLZ", moves=(), shelf=None)
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}").json()
        self.assertEqual((r["total"], r["rows"]), (0, []))

    def test_search_matches_arabic_name_and_barcode_case_insensitively(self):
        self.mk("SL8BC", moves=[("purchase", 5)], shelf=5)
        db = SessionLocal()
        try:
            from app.models import Medicine as M
            m = db.query(M).filter(M.barcode == "SL8BC").one()
            m.name_en = "SL8 Gamma"
            m.name_ar = "دواء جاما"
            db.commit()
        finally:
            db.close()
        for needle in ("جاما", "sl8bc", "GAMMA"):
            res = self.call("admin", "GET", f"/api/inventory/stock-ledger?q={needle}").json()
            self.assertEqual(res["total"], 1, needle)
            self.assertEqual(res["rows"][0]["barcode"], "SL8BC", needle)

    def test_totals_span_all_pages_not_just_the_visible_page(self):
        self.mk("SL9Alpha", moves=[("purchase", 5)], shelf=5)
        self.mk("SL9Beta", moves=[("purchase", 7)], shelf=7)
        first = self.call("admin", "GET", "/api/inventory/stock-ledger?q=SL9&limit=1").json()
        self.assertEqual((first["total"], len(first["rows"])), (2, 1))
        self.assertEqual((first["totals"]["received"], first["totals"]["closing"]), (12, 12))
        second = self.call("admin", "GET", "/api/inventory/stock-ledger?q=SL9&limit=1&offset=1").json()
        self.assertEqual((len(second["rows"]), second["totals"]["closing"]), (1, 12))
        self.assertNotEqual(first["rows"][0]["medicine_id"], second["rows"][0]["medicine_id"])

    def test_limit_and_offset_out_of_range_are_rejected(self):
        self.assertEqual(self.call("admin", "GET", "/api/inventory/stock-ledger?limit=0").status_code, 422)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/stock-ledger?limit=99999").status_code, 422)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/stock-ledger?offset=-1").status_code, 422)

    def test_search_totals_paging_and_roles(self):
        self.build("SL4Zeta")
        res = self.call("admin", "GET", "/api/inventory/stock-ledger?q=SL4Zeta&limit=1").json()
        self.assertEqual((res["total"], len(res["rows"])), (1, 1))
        self.assertEqual(res["totals"]["closing"], res["rows"][0]["closing"])
        self.assertEqual(self.call("cashier", "GET", "/api/inventory/stock-ledger").status_code, 403)

    def test_totals_include_on_hand_now_when_the_period_ends_today(self):
        a = self.build("SLTOT5", shelf=12)
        b = self.build("SLTOT6", shelf=15)
        res = self.call("admin", "GET", "/api/inventory/stock-ledger?q=SLTOT&limit=100").json()
        self.assertEqual(sorted(r["medicine_id"] for r in res["rows"]), sorted([a, b]))
        self.assertEqual(res["totals"]["on_hand_now"], 27)
        self.assertEqual(res["totals"]["on_hand_now"], sum(r["on_hand_now"] for r in res["rows"]))

    def test_totals_omit_on_hand_now_for_a_past_period(self):
        self.build("SL7", shelf=12)
        first = clock.today().replace(day=1)
        res = self.call("admin", "GET", "/api/inventory/stock-ledger?q=SL7&date_to=" + (first - timedelta(days=1)).isoformat()).json()
        self.assertNotIn("on_hand_now", res["totals"])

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
                db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type=kind, quantity_change=q, created_at=when))
            db.commit()
            return m.id
        finally:
            db.close()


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


    def test_a_multi_year_range_aggregates_everything(self):
        today = clock.today()  # inside the 731-day cap, relative to the test clock
        mid = self.build_at("SLY1", [("purchase", 10, datetime.combine(today - timedelta(days=700), datetime.min.time())),
                                     ("sale", -3, datetime.combine(today - timedelta(days=100), datetime.min.time()))])
        r = self.row(mid, date_from=(today - timedelta(days=729)).isoformat(), date_to=(today - timedelta(days=1)).isoformat())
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
    def test_long_medicine_list_pages_in_name_order_with_full_totals(self):
        """More than 500 medicines with movements take the no-IN-list path: same order, paging, search and totals."""
        today = clock.today()
        when = datetime.combine(today.replace(day=1), datetime.min.time()) + timedelta(hours=8)
        db = SessionLocal()
        try:
            for i in range(520):
                m = Medicine(name_en=f"SLBulk{i:04d}", name_ar="دواء", barcode=f"SLB{i:04d}", category="x", dosage_form="Tablet",
                             purchase_price=2, selling_price=5, min_stock=1)
                db.add(m)
                db.flush()
                db.add(StockMovement(units_per_box=1, medicine_id=m.id, branch_id=self.branch_id, movement_type="purchase", quantity_change=2, created_at=when))
            db.commit()
        finally:
            db.close()
        first = self.call("admin", "GET", f"/api/inventory/stock-ledger?q=SLBulk&branch_id={self.branch_id}&limit=3&offset=0").json()
        self.assertEqual(first["total"], 520)
        self.assertEqual([r["medicine_name_en"] for r in first["rows"]], ["SLBulk0000", "SLBulk0001", "SLBulk0002"])
        self.assertEqual(first["totals"]["received"], 1040)
        last = self.call("admin", "GET", f"/api/inventory/stock-ledger?q=SLBulk&branch_id={self.branch_id}&limit=3&offset=518").json()
        self.assertEqual([r["medicine_name_en"] for r in last["rows"]], ["SLBulk0518", "SLBulk0519"])
        one = self.call("admin", "GET", f"/api/inventory/stock-ledger?q=SLB0007&branch_id={self.branch_id}").json()
        self.assertEqual((one["total"], one["rows"][0]["medicine_name_en"]), (1, "SLBulk0007"))

    def test_search_treats_percent_and_underscore_as_plain_text(self):
        self.build("SLW1x")
        self.build("SLW_y")
        names = lambda q: {r["medicine_name_en"] for r in self.call("admin", "GET", f"/api/inventory/stock-ledger?q={q}").json()["rows"]}
        self.assertEqual(names("SLW_"), {"SLW_y"})  # "_" is not a one-character wildcard
        self.assertEqual(names("%25"), set())  # "%" is not match-everything
        self.assertEqual(names("SLW"), {"SLW1x", "SLW_y"})

    def test_an_unknown_branch_is_a_400_with_the_stable_code(self):
        r = self.call("admin", "GET", "/api/inventory/stock-ledger?branch_id=424242")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "branch_invalid", r.text)

    def test_the_response_shape_is_stable(self):
        mid = self.build("SLShape")
        res = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}").json()
        self.assertTrue({"date_from", "date_to", "branch_id", "total", "rows", "totals"} <= set(res), res)
        kinds = ["received", "sold", "customer_returned", "supplier_returned", "counted", "adjusted",
                 "disposed", "transferred_in", "transferred_out", "other"]
        row = res["rows"][0]
        self.assertTrue({"medicine_id", "medicine_name_en", "medicine_name_ar", "barcode", "opening",
                         "closing", "on_hand_now", "difference", *kinds} <= set(row), row)
        self.assertTrue({"opening", "closing", *kinds} <= set(res["totals"]), res["totals"])

    def test_search_text_over_the_max_length_is_rejected(self):
        r = self.call("admin", "GET", "/api/inventory/stock-ledger?q=" + "x" * 101)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "validation_error", r.text)

    def test_the_role_gate_also_excludes_assistants(self):
        self.assertEqual(self.call("pharmacist", "GET", "/api/inventory/stock-ledger").status_code, 200)
        self.assertEqual(self.call("assistant", "GET", "/api/inventory/stock-ledger").status_code, 403)

    def test_inverted_date_range_is_rejected(self):
        r = self.call("admin", "GET", "/api/inventory/stock-ledger?date_from=2026-02-10&date_to=2026-02-01")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "date_range_invalid", r.text)

    def test_period_over_two_years_is_rejected_and_two_years_is_allowed(self):
        mid = self.build("SLY")
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}&date_from=2020-01-01&date_to=2022-01-02")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "date_range_too_long", r.text)
        ok = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}&date_from=2020-01-01&date_to=2021-12-31")
        self.assertEqual(ok.status_code, 200, ok.text)  # 730 days is inside the cap
        ex = self.call("admin", "GET", f"/api/inventory/stock-ledger/export?medicine_id={mid}&date_from=2020-01-01&date_to=2022-01-02")
        self.assertEqual(ex.status_code, 400, ex.text)  # the export is capped too

    def test_export_is_a_bom_csv_with_arabic_headers_and_the_same_numbers(self):
        mid = self.build("SLX", shelf=12)  # opening 17 this month, sold -4, disposed -1, closing 12, on hand 12
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger/export?medicine_id={mid}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("attachment", r.headers["content-disposition"])
        self.assertIn("text/csv", r.headers["content-type"])
        self.assertTrue(r.text.startswith("\ufeff"), "CSV must start with a BOM so Excel reads the Arabic")
        lines = r.text.splitlines()
        header, row = lines[0], lines[1]
        for h in ("الدواء", "أول المدة", "وارد", "مبيعات", "إتلاف", "آخر المدة", "الموجود الآن", "الفرق"):
            self.assertIn(h, header)
        self.assertIn('"دواء"', row)
        self.assertIn('"SLX"', row)
        cells = [c.strip('"') for c in row.split(",")]
        self.assertEqual(cells[2], "17")   # opening (last month's 20 - 3)
        self.assertEqual(cells[-3], "12")  # closing
        self.assertEqual(cells[-2], "12")  # on hand now
        self.assertEqual(cells[-1], "0")   # difference
