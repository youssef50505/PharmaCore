"""Scan-based stock counts: scans add up per batch, nothing changes until apply, lot choice is never guessed,
movements after a scan are kept, apply cannot run twice. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class StockCountTests(_Base):
    locals().update(_INHERITED)

    def med(self, tag, lots, branch=None):
        """lots: [(lot, qty)] in the first branch (or the given one). Returns (medicine_id, [batch ids], branch)."""
        db = SessionLocal()
        try:
            br = branch or db.query(Branch).order_by(Branch.id).first().id
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add(m)
            db.flush()
            ids = []
            for i, (lot, q) in enumerate(lots):
                b = MedicineBatch(medicine_id=m.id, branch_id=br, batch_number=lot, expiry_date=clock.today() + timedelta(days=100 + i),
                                  quantity=q, initial_quantity=q, purchase_price=3, selling_price=6, status="active")
                db.add(b)
                db.flush()
                ids.append(b.id)
            db.commit()
            return m.id, ids, br
        finally:
            db.close()

    def qty(self, bid):
        db = SessionLocal()
        try:
            return db.get(MedicineBatch, bid).quantity
        finally:
            db.close()

    def open(self, br, role="admin"):
        r = self.call(role, "POST", "/api/inventory/counts", {"branch_id": br})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def scan(self, cid, barcode, **kw):
        return self.call("admin", "POST", f"/api/inventory/counts/{cid}/scan", {"barcode": barcode, **kw})

    def test_open_count_with_a_branch_that_does_not_exist_is_a_404_not_a_409(self):
        r = self.call("admin", "POST", "/api/inventory/counts", {"branch_id": 424242})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "branch_not_found")

    def test_overview_with_a_branch_that_does_not_exist_is_a_404(self):
        r = self.call("admin", "GET", "/api/inventory/overview?branch_id=424242")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "branch_not_found")

    def test_scan_finds_the_medicine_by_arabic_digits_and_by_a_carton_gtin14(self):
        """A keypad in Arabic digits or a carton scan (GTIN-14 = 0 + the stored EAN-13) used to answer 'No medicine has this barcode'."""
        med, (b,), br = self.med("6221001999015", [("L1", 10)])
        cid = self.open(br)
        arabic = "6221001999015".translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
        for code in (arabic, "06221001999015", " 6221001999015 "):
            r = self.scan(cid, code)
            self.assertEqual((r.status_code, r.json().get("status")), (200, "counted"), (code, r.text))
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        self.assertEqual(d["units_counted"], 3)

    def test_scans_add_up_and_stock_is_untouched_until_apply(self):
        med, (b,), br = self.med("SC1", [("L1", 10)])
        cid = self.open(br)
        for _ in range(3):
            self.assertEqual(self.scan(cid, "SC1").json()["status"], "counted")
        r = self.scan(cid, "SC1", quantity=4).json()
        self.assertEqual((r["counted_quantity"], r["system_quantity"], r["variance"]), (7, 10, -3))
        self.assertEqual(self.qty(b), 10)
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        self.assertEqual((d["units_counted"], d["variance_units"], d["lines_with_variance"], d["status"]), (7, -3, 1, "open"))
        self.assertEqual(d["variance_value"], -9.0)
        a = self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply")
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(self.qty(b), 7)
        self.assertEqual(a.json()["adjusted_count"], 1)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(StockMovement).filter(StockMovement.batch_id == b, StockMovement.movement_type == "stocktake").count(), 1)
        finally:
            db.close()

    def test_set_mode_replaces_and_remove_line_and_empty_apply(self):
        med, (b,), br = self.med("SC2", [("L1", 5)])
        cid = self.open(br)
        self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply").json()["detail"].lower().count("scan"), 1)
        self.scan(cid, "SC2", quantity=9)
        self.assertEqual(self.scan(cid, "SC2", quantity=2, mode="set").json()["counted_quantity"], 2)
        self.assertEqual(self.scan(cid, "SC2", quantity=0, mode="add").status_code, 422)
        self.assertEqual(self.call("admin", "DELETE", f"/api/inventory/counts/{cid}/lines/{b}").status_code, 200)
        self.assertEqual(self.call("admin", "DELETE", f"/api/inventory/counts/{cid}/lines/{b}").status_code, 404)
        self.assertEqual(self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()["lines"], 0)

    def test_several_lots_ask_which_one_and_never_guess(self):
        med, (b1, b2), br = self.med("SC3", [("A", 5), ("B", 6)])
        cid = self.open(br)
        r = self.scan(cid, "SC3").json()
        self.assertEqual(r["status"], "batch_required")
        self.assertEqual([c["batch_number"] for c in r["candidates"]], ["A", "B"])
        self.assertEqual(self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()["lines"], 0)
        ok = self.scan(cid, "SC3", batch_number="b", quantity=6).json()
        self.assertEqual((ok["status"], ok["batch_id"], ok["variance"]), ("counted", b2, 0))
        self.assertEqual(self.scan(cid, "SC3", batch_number="ZZ").status_code, 404)
        self.assertEqual(self.scan(cid, "NO-SUCH").status_code, 404)

    def test_sales_after_the_scan_are_kept_when_applying(self):
        med, (b,), br = self.med("SC4", [("L1", 10)])
        cid = self.open(br)
        self.scan(cid, "SC4", quantity=8, mode="set")  # shelf shows 8, system says 10
        db = SessionLocal()
        try:
            db.get(MedicineBatch, b).quantity = 7  # three units sold after the scan
            db.commit()
        finally:
            db.close()
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        self.assertEqual(d["rows"][0]["variance"], -2)
        self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply").status_code, 200)
        self.assertEqual(self.qty(b), 5)  # 8 counted minus the 3 sold afterwards

    def test_a_sale_committed_while_applying_is_kept_not_overwritten(self):
        # another worker's POS sale lands after the count read its batches, before the stocktake locks them:
        # the locked read must be what the drift rule starts from, or the sale is silently overwritten
        from unittest import mock

        from app.modules.inventory import stock_service

        med, (b,), br = self.med("SCR", [("L1", 10)])
        cid = self.open(br)
        self.scan(cid, "SCR", quantity=8, mode="set")
        real = stock_service.apply_stocktake

        def sell_during_apply(items, db, current_user):
            db2 = SessionLocal()
            try:
                db2.query(MedicineBatch).filter(MedicineBatch.id == b).update({"quantity": 7})  # three units sold
                db2.commit()
            finally:
                db2.close()
            return real(items=items, db=db, current_user=current_user)

        with mock.patch.object(stock_service, "apply_stocktake", sell_during_apply):
            self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply").status_code, 200)
        self.assertEqual(self.qty(b), 5)  # 8 counted minus the 3 sold while applying

    def test_apply_twice_and_scan_after_apply_are_refused(self):
        med, (b,), br = self.med("SC5", [("L1", 4)])
        cid = self.open(br)
        self.scan(cid, "SC5", quantity=3)
        self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply").status_code, 200)
        second = self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply")
        self.assertEqual((second.status_code, second.json()["code"]), (400, "count_not_open"))
        self.assertEqual(self.scan(cid, "SC5").json()["code"], "count_not_open")
        self.assertEqual(self.qty(b), 3)

    def test_uncounted_batches_are_reported_not_touched_and_cancel_works(self):
        med, (b1,), br = self.med("SC6", [("L1", 4)])
        med2, (b2,), _ = self.med("SC7", [("L1", 9)], branch=br)
        cid = self.open(br)
        self.scan(cid, "SC6", quantity=4)
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        self.assertGreaterEqual(d["uncounted_batches"], 1)
        self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/cancel").json()["status"], "cancelled")
        self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply").json()["code"], "count_not_open")
        self.assertEqual(self.qty(b2), 9)
        listed = self.call("admin", "GET", "/api/inventory/counts?status=cancelled").json()
        self.assertIn(cid, [r["id"] for r in listed["rows"]])

    def test_roles_and_branch_scope(self):
        med, (b,), br = self.med("SC8", [("L1", 4)])
        self.assertEqual(self.call("cashier", "POST", "/api/inventory/counts", {"branch_id": br}).status_code, 403)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/counts/999999").status_code, 404)
        db = SessionLocal()
        try:
            from app.models import User
            mine = db.query(User).filter(User.username == "pharmacist").first().branch_id
            other = [x.id for x in db.query(Branch).order_by(Branch.id).all() if x.id != mine][0]
        finally:
            db.close()
        self.assertEqual(mine is not None, True)
        cid = self.open(other)  # a count in another branch
        self.assertEqual(self.call("pharmacist", "GET", f"/api/inventory/counts/{cid}").status_code, 403)
        self.assertEqual(self.call("pharmacist", "POST", "/api/inventory/counts", {"branch_id": other}).status_code, 403)
        own = self.call("pharmacist", "POST", "/api/inventory/counts", {})
        self.assertEqual((own.status_code, own.json()["branch_id"]), (200, mine))
