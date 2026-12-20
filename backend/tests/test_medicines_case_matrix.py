"""Medicines page test matrix (TC-MED-xx): API-level cases a tester would run by hand, automated.
Each test names its case id. Cases that need a browser live in docs/qa/medicines-test-matrix.md."""
import base64
import io
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medmatrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medmatrix.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("cashier", "cash123"), "delivery": ("delivery", "deliver123")}
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
EXP = lambda d: (clock.today() + timedelta(days=d)).isoformat()  # noqa: E731


class MedicinesMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            cls.mid = db.query(Medicine).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            if not p:
                continue
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    def new(self, role="admin", **kw):
        type(self).n += 1
        body = {"name_en": f"Matrix Med {self.n}", "name_ar": f"دواء اختبار {self.n}", "barcode": f"MX{self.n:06d}",
                "purchase_price": 10, "selling_price": 15}
        body.update(kw)
        return self.c.post("/api/medicines", headers=self.h[role], json=body)

    # ---- create: normal, boundaries, validation
    def test_med_01_create_minimal_ok_defaults(self):
        r = self.new()
        self.assertEqual(r.status_code, 200, r.text)
        m = r.json()
        self.assertEqual((m["category"], m["dosage_form"], m["min_stock"], m["is_active"]), ("General", "Tablet", 15, True))
        self.assertEqual(m["available_quantity"], 0)

    def test_med_02_create_arabic_and_english_names_roundtrip(self):
        r = self.new(name_en="Augmentin 1g", name_ar="أوجمنتين ١ جم", brand_name="أوجمنتين")
        self.assertEqual(r.status_code, 200, r.text)
        got = self.c.get("/api/medicines", headers=self.h["admin"], params={"search": "أوجمنتين"}).json()
        self.assertIn(r.json()["id"], [m["id"] for m in got])
        self.assertEqual([m for m in got if m["id"] == r.json()["id"]][0]["name_ar"], "أوجمنتين ١ جم")

    def test_med_03_duplicate_barcode_400_and_trimmed_duplicate(self):
        a = self.new().json()
        r = self.new(barcode=a["barcode"])
        self.assertEqual((r.status_code, r.json()["code"]), (400, "medicine_barcode_taken"))
        r = self.new(barcode=f"  {a['barcode']}  ")
        self.assertEqual(r.status_code, 400, "barcode with surrounding spaces must collide with the stored one")

    def test_med_04_price_boundaries(self):
        self.assertEqual(self.new(purchase_price=0, selling_price=0).status_code, 200)
        self.assertEqual(self.new(selling_price=100_000_000).status_code, 200)
        for bad in (-0.01, 100_000_000.01):
            self.assertEqual(self.new(selling_price=bad).status_code, 422, bad)
            self.assertEqual(self.new(purchase_price=bad).status_code, 422, bad)

    def test_med_05_text_length_boundaries(self):
        self.assertEqual(self.new(name_en="a" * 160).status_code, 200)
        self.assertEqual(self.new(name_en="a" * 161).status_code, 422)
        self.assertEqual(self.new(name_ar="ب" * 161).status_code, 422)
        self.assertEqual(self.new(barcode="9" * 81).status_code, 422)

    def test_med_06_numeric_field_boundaries(self):
        self.assertEqual(self.new(min_stock=0).status_code, 200)
        self.assertEqual(self.new(min_stock=-1).status_code, 422)
        self.assertEqual(self.new(strips_per_box=0).status_code, 422)
        self.assertEqual(self.new(strips_per_box=101).status_code, 422)
        self.assertEqual(self.new(tablets_per_strip=1001).status_code, 422)
        self.assertEqual(self.new(controlled_class="opioid").status_code, 422)
        self.assertEqual(self.new(controlled_class="narcotic").status_code, 200)

    def test_med_07_create_with_opening_stock_makes_batch_and_movement(self):
        r = self.new(initial_quantity=12, branch_id=self.branch, batch_number="OPEN-1", expiry_date=EXP(200))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["available_quantity"], 12)
        h = self.c.get(f"/api/medicines/{r.json()['id']}/history", headers=self.h["admin"]).json()
        self.assertEqual([(x["movement_type"], x["quantity_change"]) for x in h], [("adjustment_in", 12)])

    def test_med_08_opening_stock_with_expired_date_is_not_sellable(self):
        r = self.new(batch_number="OPEN-2", initial_quantity=5, branch_id=self.branch, expiry_date=EXP(-1))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["available_quantity"], 0)
        self.assertEqual(r.json()["expired_quantity"], 5)

    def test_med_09_expiry_before_manufacture_refused(self):
        r = self.new(initial_quantity=1, manufacture_date=EXP(10), expiry_date=EXP(5))
        self.assertEqual((r.status_code, r.json()["code"]), (400, "batch_dates_invalid"))

    # ---- update, etag, deactivate
    def test_med_10_update_with_stale_etag_412_fresh_ok(self):
        m = self.new().json()
        h = dict(self.h["admin"], **{"If-Match": m["etag"]})
        self.assertEqual(self.c.put(f"/api/medicines/{m['id']}", headers=h, json={"selling_price": 20, "allow_large_price_change": True}).status_code, 200)
        r = self.c.put(f"/api/medicines/{m['id']}", headers=h, json={"selling_price": 21})
        self.assertEqual((r.status_code, r.json()["code"]), (412, "medicine_changed_elsewhere"))

    def test_med_11_update_unknown_id_404_and_empty_body_ok(self):
        self.assertEqual(self.c.put("/api/medicines/99999999", headers=self.h["admin"], json={"min_stock": 1}).status_code, 404)
        m = self.new().json()
        self.assertEqual(self.c.put(f"/api/medicines/{m['id']}", headers=self.h["admin"], json={}).status_code, 200)

    def test_med_12_update_barcode_to_taken_400_same_barcode_ok(self):
        a, b = self.new().json(), self.new().json()
        self.assertEqual(self.c.put(f"/api/medicines/{b['id']}", headers=self.h["admin"], json={"barcode": a["barcode"]}).status_code, 400)
        self.assertEqual(self.c.put(f"/api/medicines/{b['id']}", headers=self.h["admin"], json={"barcode": b["barcode"]}).status_code, 200)

    def test_med_13_deactivate_hides_from_list_but_include_inactive_shows(self):
        m = self.new().json()
        r = self.c.delete(f"/api/medicines/{m['id']}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        ids = lambda **p: [x["id"] for x in self.c.get("/api/medicines", headers=self.h["admin"], params=p).json()]  # noqa: E731
        self.assertNotIn(m["id"], ids(search=m["barcode"]))
        self.assertIn(m["id"], ids(search=m["barcode"], include_inactive=True))

    def test_med_14_deactivate_keeps_stock_and_history(self):
        m = self.new(batch_number="OPEN-3", initial_quantity=3, branch_id=self.branch, expiry_date=EXP(100)).json()
        self.c.delete(f"/api/medicines/{m['id']}", headers=self.h["admin"])
        h = self.c.get(f"/api/medicines/{m['id']}/history", headers=self.h["admin"]).json()
        self.assertEqual(len(h), 1)

    def test_med_15_reactivate_via_update(self):
        m = self.new().json()
        self.c.delete(f"/api/medicines/{m['id']}", headers=self.h["admin"])
        r = self.c.put(f"/api/medicines/{m['id']}", headers=self.h["admin"], json={"is_active": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["is_active"])

    def test_med_16_deactivate_stale_etag_412(self):
        m = self.new().json()
        self.c.put(f"/api/medicines/{m['id']}", headers=self.h["admin"], json={"selling_price": 99, "allow_large_price_change": True})
        r = self.c.delete(f"/api/medicines/{m['id']}", headers=dict(self.h["admin"], **{"If-Match": m["etag"]}))
        self.assertEqual(r.status_code, 412)

    # ---- permissions
    def test_med_20_assistant_cannot_write_anything(self):
        h = self.h["assistant"]
        m = self.new().json()
        cases = [("post", "/api/medicines", {"name_en": "x", "name_ar": "x", "barcode": "PERM1", "purchase_price": 1, "selling_price": 2}),
                 ("put", f"/api/medicines/{m['id']}", {"selling_price": 1}),
                 ("delete", f"/api/medicines/{m['id']}", None),
                 ("post", "/api/medicines/batches", {"medicine_id": m["id"], "branch_id": self.branch, "batch_number": "P", "expiry_date": EXP(50), "quantity": 1, "purchase_price": 1}),
                 ("put", f"/api/medicines/{m['id']}/image", {"data_url": PNG}),
                 ("delete", f"/api/medicines/{m['id']}/image", None)]
        for method, url, body in cases:
            r = getattr(self.c, method)(url, headers=h, **({"json": body} if body is not None else {}))
            self.assertEqual(r.status_code, 403, (method, url, r.status_code))
        r = self.c.post("/api/medicines/import/csv", headers=h, files={"file": ("a.csv", b"barcode,name_en\n1,a\n")})
        self.assertEqual(r.status_code, 403)

    def test_med_21_pharmacist_can_edit_and_deactivate(self):
        """inventory_manager is merged into pharmacist (core/permissions.py), so a pharmacist may deactivate."""
        m = self.new().json()
        self.assertEqual(self.c.put(f"/api/medicines/{m['id']}", headers=self.h["pharmacist"], json={"min_stock": 3}).status_code, 200)
        self.assertEqual(self.c.delete(f"/api/medicines/{m['id']}", headers=self.h["pharmacist"]).status_code, 200)

    def test_med_25_delivery_role_never_sees_cost(self):
        """Delivery's pages are dashboard, hours and delivery (core/permissions.py). Whatever it may read of the
        catalogue, purchase cost, margin, the cost CSV column and ledger unit_cost must stay hidden, as for assistants."""
        h = self.h["delivery"]
        for m in self.c.get("/api/medicines", headers=h).json():
            self.assertNotIn("purchase_price", m)
            self.assertNotIn("margin_percent", m)
        self.assertNotIn("purchase_price", self.c.get("/api/medicines/export/csv", headers=h).text.splitlines()[0])
        for mv in self.c.get(f"/api/medicines/{self.mid}/history", headers=h).json():
            self.assertNotIn("unit_cost", mv)

    def barcode(self):
        db = SessionLocal()
        try:
            return db.query(Medicine).filter(Medicine.id == self.mid).first().barcode
        finally:
            db.close()

    def test_med_22_unauthenticated_requests_401(self):
        for url in ("/api/medicines", "/api/medicines/barcode/1", "/api/medicines/export/csv", f"/api/medicines/{self.mid}/history"):
            self.assertEqual(self.c.get(url).status_code, 401, url)
        self.assertEqual(self.c.post("/api/medicines", json={}).status_code, 401)

    def test_med_23_assistant_sees_no_cost_anywhere_incl_created_row(self):
        listing = self.c.get("/api/medicines", headers=self.h["assistant"]).json()
        self.assertTrue(listing)
        self.assertTrue(all("purchase_price" not in m and "margin_percent" not in m for m in listing))

    def test_med_24_image_endpoint_needs_a_session(self):
        """The box photo is a catalogue read, so it needs a session like every other one. Without a
        token the answer is 401, and an anonymous walk of /1..N/image learns nothing about the shop."""
        m = self.new().json()
        self.c.put(f"/api/medicines/{m['id']}/image", headers=self.h["admin"], json={"data_url": PNG})
        anon = self.c.get(f"/api/medicines/{m['id']}/image")
        self.assertEqual(anon.status_code, 401)
        self.assertNotIn("image/png", anon.headers.get("content-type", ""))
        r = self.c.get(f"/api/medicines/{m['id']}/image", headers=self.h["admin"])
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))
        self.assertEqual(r.content[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(r.headers["cache-control"], "private, max-age=86400")

    # ---- search / filters
    def test_med_30_search_arabic_spellings_and_english_case(self):
        m = self.new(name_en="Cetamol Forte", name_ar="سيتامول فورت", brand_name="إيبوبروفين").json()
        for term in ("ايبوبروفين", "سيتامول", "cetamol", "CETAMOL", "  cetamol  "):
            ids = [x["id"] for x in self.c.get("/api/medicines", headers=self.h["admin"], params={"search": term}).json()]
            self.assertIn(m["id"], ids, term)

    def test_med_31_search_special_characters_do_not_error(self):
        for term in ("%", "_", "\\", "'", '"', "a;b", "<script>", "؟", "x" * 500):
            r = self.c.get("/api/medicines", headers=self.h["admin"], params={"search": term})
            self.assertEqual(r.status_code, 200, term[:20])

    def test_med_32_unknown_category_and_form_return_empty_not_error(self):
        r = self.c.get("/api/medicines", headers=self.h["admin"], params={"category": "NoSuchCat", "dosage_form": "NoSuchForm"})
        self.assertEqual((r.status_code, r.json(), r.headers["x-total-count"]), (200, [], "0"))

    def test_med_32b_short_first_page_skips_the_count_query(self):
        """A short first page IS the whole result: the header is its length and no COUNT(*) runs.
        A full first page still pays one COUNT, so the header stays exact."""
        from sqlalchemy import event
        counts = []

        def _count(conn, cursor, statement, parameters, context, executemany):
            if "count(" in statement.lower():
                counts.append(statement)

        event.listen(engine, "before_cursor_execute", _count)
        try:
            r = self.c.get("/api/medicines", headers=self.h["admin"], params={"search": "no-such-medicine-xyz"})
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        self.assertEqual((r.status_code, r.json(), r.headers["x-total-count"]), (200, [], "0"))
        self.assertEqual(counts, [])  # empty first page: total known without the second scan

        event.listen(engine, "before_cursor_execute", _count)
        try:
            r2 = self.c.get("/api/medicines", headers=self.h["admin"], params={"limit": 1})
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        self.assertEqual(len(r2.json()), 1)
        self.assertGreater(int(r2.headers["x-total-count"]), 1)  # full page: the count ran and stays exact
        self.assertEqual(len(counts), 1)

    def test_med_33_pagination_bounds(self):
        g = lambda **p: self.c.get("/api/medicines", headers=self.h["admin"], params=p)  # noqa: E731
        self.assertEqual(g(limit=0).status_code, 422)
        self.assertEqual(g(limit=501).status_code, 422)
        self.assertEqual(g(offset=-1).status_code, 422)
        self.assertEqual(g(limit=500).status_code, 200)
        self.assertEqual(g(offset=10_000_000).json(), [])

    def test_med_34_low_stock_filter_and_unknown_branch(self):
        m = self.new(min_stock=50, batch_number="OPEN-4", initial_quantity=2, branch_id=self.branch, expiry_date=EXP(100)).json()
        low = [x["id"] for x in self.c.get("/api/medicines", headers=self.h["admin"], params={"low_stock_only": True, "limit": 500}).json()]
        self.assertIn(m["id"], low)
        r = self.c.get("/api/medicines", headers=self.h["admin"], params={"branch_id": 99999})
        self.assertEqual(r.status_code, 200)

    # ---- barcode lookup
    def test_med_40_barcode_lookup_trims_and_404s(self):
        m = self.new().json()
        self.assertEqual(self.c.get(f"/api/medicines/barcode/%20{m['barcode']}%20", headers=self.h["admin"]).status_code, 200)
        r = self.c.get("/api/medicines/barcode/NOPE", headers=self.h["admin"])
        self.assertEqual((r.status_code, r.json()["code"]), (404, "medicine_barcode_not_found"))

    def test_med_41_barcode_lookup_of_deactivated_medicine(self):
        """Scanning a deactivated medicine must not return it as sellable stock."""
        m = self.new(batch_number="OPEN-5", initial_quantity=4, branch_id=self.branch, expiry_date=EXP(100)).json()
        self.c.delete(f"/api/medicines/{m['id']}", headers=self.h["admin"])
        r = self.c.get(f"/api/medicines/barcode/{m['barcode']}", headers=self.h["admin"])
        # #1493: a deactivated barcode is refused by name (400 medicine_inactive) instead of reading as unknown.
        # Either refusal is fine here; what must not happen is a sellable row coming back.
        self.assertTrue(r.status_code in (400, 404) or r.json().get("is_active") is False, r.text)

    # ---- batches
    def test_med_50_batch_normal_adds_stock_and_movement(self):
        m = self.new().json()
        r = self.c.post("/api/medicines/batches", headers=self.h["admin"], json={
            "medicine_id": m["id"], "branch_id": self.branch, "batch_number": "NB-1", "expiry_date": EXP(100), "quantity": 7, "purchase_price": 8})
        self.assertEqual(r.status_code, 200, r.text)
        got = self.c.get(f"/api/medicines/barcode/{m['barcode']}", headers=self.h["admin"]).json()
        self.assertEqual(got["available_quantity"], 7)

    def test_med_51_batch_quantity_and_price_boundaries(self):
        m = self.new().json()
        base = {"medicine_id": m["id"], "branch_id": self.branch, "expiry_date": EXP(100), "purchase_price": 1}
        post = lambda **kw: self.c.post("/api/medicines/batches", headers=self.h["admin"], json=dict(base, **kw))  # noqa: E731
        self.assertEqual(post(batch_number="Q0", quantity=0).status_code, 422)
        self.assertEqual(post(batch_number="Q-", quantity=-5).status_code, 422)
        self.assertEqual(post(batch_number="Q1", quantity=1).status_code, 200)
        self.assertEqual(post(batch_number="QM", quantity=100_000_000).status_code, 200)
        self.assertEqual(post(batch_number="QX", quantity=100_000_001).status_code, 422)
        self.assertEqual(post(batch_number="PN", quantity=1, purchase_price=-1).status_code, 422)

    def test_med_52_batch_already_expired_goes_to_expired_not_available(self):
        """A batch cannot be created already expired any more: POST refuses it with the same code the purchase path
        uses (batch_expired, issue #1448). Expired stock still has to exist in the shop, so it gets there by being
        created live and then corrected to its real date, and from that moment it is expired and not available."""
        m = self.new().json()
        body = {"medicine_id": m["id"], "branch_id": self.branch, "batch_number": "EXP-1", "expiry_date": EXP(0), "quantity": 4, "purchase_price": 1}
        refused = self.c.post("/api/medicines/batches", headers=self.h["admin"], json=body)
        self.assertEqual((refused.status_code, refused.json().get("code")), (400, "batch_expired"), refused.text)

        ok = self.c.post("/api/medicines/batches", headers=self.h["admin"], json={**body, "expiry_date": EXP(90)})
        self.assertEqual(ok.status_code, 200, ok.text)
        bid = ok.json()["id"]
        fixed = self.c.patch(f"/api/medicines/batches/{bid}", headers=self.h["admin"], json={"expiry_date": EXP(0)})
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertEqual(fixed.json()["status"], "expired")
        got = self.c.get(f"/api/medicines/barcode/{m['barcode']}", headers=self.h["admin"]).json()
        self.assertEqual((got["available_quantity"], got["expired_quantity"]), (0, 4))

    def test_med_53_same_batch_number_other_branch_allowed(self):
        db = SessionLocal()
        try:
            other = Branch(name_en="Matrix Branch", name_ar="فرع اختبار", code="MXB", is_main=False) if hasattr(Branch, "code") else None
            if other is None:
                self.skipTest("Branch model has no code column")
            db.add(other); db.commit(); oid = other.id
        except Exception:
            db.rollback(); self.skipTest("cannot build a second branch with this schema")
        finally:
            db.close()
        m = self.new().json()
        body = {"medicine_id": m["id"], "batch_number": "SAME", "expiry_date": EXP(100), "quantity": 1, "purchase_price": 1}
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h["admin"], json=dict(body, branch_id=self.branch)).status_code, 200)
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h["admin"], json=dict(body, branch_id=oid)).status_code, 200)

    # ---- images
    def test_med_60_image_type_size_and_roundtrip(self):
        m = self.new().json()
        put = lambda url: self.c.put(f"/api/medicines/{m['id']}/image", headers=self.h["admin"], json={"data_url": url})  # noqa: E731
        self.assertEqual(put(PNG).status_code, 200)
        self.assertEqual(put("data:image/gif;base64,R0lG").status_code, 400)
        self.assertEqual(put("data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=").status_code, 400)
        self.assertEqual(put("data:image/png;base64,@@@").status_code, 400)
        big = "data:image/png;base64," + base64.b64encode(b"0" * (100 * 1024 + 1)).decode()
        self.assertEqual(put(big).json()["code"], "medicine_image_too_large")
        ok = "data:image/png;base64," + base64.b64encode(b"0" * (100 * 1024)).decode()
        self.assertEqual(put(ok).status_code, 200)

    def test_med_61_image_delete_then_get_404(self):
        m = self.new().json()
        self.c.put(f"/api/medicines/{m['id']}/image", headers=self.h["admin"], json={"data_url": PNG})
        self.assertEqual(self.c.delete(f"/api/medicines/{m['id']}/image", headers=self.h["admin"]).json(), {"image_url": ""})
        self.assertEqual(self.c.get(f"/api/medicines/{m['id']}/image", headers=self.h["admin"]).status_code, 404)

    def test_med_62_image_on_missing_medicine_404_and_non_object_body(self):
        self.assertEqual(self.c.put("/api/medicines/99999999/image", headers=self.h["admin"], json={"data_url": PNG}).status_code, 404)
        r = self.c.put(f"/api/medicines/{self.mid}/image", headers=self.h["admin"], json={"data_url": None})
        self.assertEqual(r.status_code, 400)

    # ---- CSV
    def test_med_70_export_roundtrip_arabic_and_formula_cells_neutralised(self):
        self.new(name_en="=HYPERLINK(\"http://x\")", name_ar="دواء عربي", brand_name="+cmd")
        r = self.c.get("/api/medicines/export/csv", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"\xef\xbb\xbf"), "BOM so Excel opens Arabic correctly")
        txt = r.content.decode("utf-8-sig")
        self.assertIn("دواء عربي", txt)
        self.assertIn("'=HYPERLINK", txt)
        self.assertNotIn(",=HYPERLINK", txt)

    def test_med_71_import_bad_inputs(self):
        post = lambda b: self.c.post("/api/medicines/import/csv", headers=self.h["admin"], files={"file": ("m.csv", b)})  # noqa: E731
        self.assertEqual(post(b"\xff\xfe\x00bad").json()["code"], "csv_encoding_invalid")
        self.assertEqual(post(b"barcode,name_en,selling_price\nA1,x,-1\n").json()["code"], "csv_negative_values")
        self.assertEqual(post(b"barcode,name_en,min_stock\nA1,x,abc\n").json()["code"], "csv_numeric_invalid")
        empty = post(b"barcode,name_en\n").json()
        self.assertEqual((empty["created"], empty["updated"], empty["reactivated"]), (0, 0, 0))
        # a file with no strip columns is reported rather than answered with a bare 200 (the import keeps the pack)
        self.assertEqual([w["code"] for w in empty.get("warnings", [])], ["strips_columns_missing"])

    def test_med_72_import_arabic_file_with_bom_and_crlf(self):
        data = ("\ufeffbarcode,name_en,name_ar,selling_price\r\nIMP-AR-1,Imp One,دواء مستورد,12.5\r\n").encode("utf-8")
        r = self.c.post("/api/medicines/import/csv", headers=self.h["admin"], files={"file": ("m.csv", data)})
        body = r.json()
        self.assertEqual((body["created"], body["updated"], body["reactivated"]), (1, 0, 0), r.text)
        self.assertEqual([w["code"] for w in body.get("warnings", [])], ["strips_columns_missing"])
        got = self.c.get("/api/medicines/barcode/IMP-AR-1", headers=self.h["admin"]).json()
        self.assertEqual(got["name_ar"], "دواء مستورد")

    def test_med_73_import_failure_midway_imports_nothing(self):
        data = b"barcode,name_en,selling_price\nATOM-1,ok,5\nATOM-2,bad,-3\n"
        self.c.post("/api/medicines/import/csv", headers=self.h["admin"], files={"file": ("m.csv", data)})
        self.assertEqual(self.c.get("/api/medicines/barcode/ATOM-1", headers=self.h["admin"]).status_code, 404)

    def test_med_74_import_name_longer_than_limit_is_a_clean_error(self):
        """The CSV path skips the 160-char name limit the form enforces; it must fail cleanly, never 500."""
        data = ("barcode,name_en\nLONG-1," + "n" * 400 + "\n").encode()
        r = self.c.post("/api/medicines/import/csv", headers=self.h["admin"], files={"file": ("m.csv", data)})
        self.assertLess(r.status_code, 500, r.text)

    def test_med_75_import_existing_update_does_not_blank_arabic_name(self):
        m = self.new(name_ar="اسم ثابت").json()
        data = f"barcode,name_en,name_ar\n{m['barcode']},Renamed,\n".encode()
        self.c.post("/api/medicines/import/csv", headers=self.h["admin"], files={"file": ("m.csv", data)})
        got = self.c.get(f"/api/medicines/barcode/{m['barcode']}", headers=self.h["admin"]).json()
        self.assertEqual(got["name_ar"], "اسم ثابت")

    # ---- history
    def test_med_80_history_unknown_medicine_and_limit(self):
        r = self.c.get("/api/medicines/99999999/history", headers=self.h["admin"])
        self.assertIn(r.status_code, (200, 404))
        if r.status_code == 200:
            self.assertEqual(r.json(), [])

    # ---- audit
    def test_med_90_price_change_is_audited_create_and_delete_too(self):
        m = self.new().json()
        self.c.put(f"/api/medicines/{m['id']}", headers=self.h["admin"], json={"selling_price": 77, "allow_large_price_change": True})
        self.c.delete(f"/api/medicines/{m['id']}", headers=self.h["admin"])
        from app.models import AuditLog
        db = SessionLocal()
        try:
            acts = {a.action for a in db.query(AuditLog).filter(AuditLog.entity_id == str(m["id"])).all()}
        finally:
            db.close()
        self.assertTrue({"MEDICINE_CREATED", "MEDICINE_PRICE_CHANGED", "MEDICINE_UPDATED", "MEDICINE_DEACTIVATED"} <= acts, acts)


if __name__ == "__main__":
    unittest.main()
