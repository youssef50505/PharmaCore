"""The ETA item code the owner registers reaches the data, and the receipt sends it (#1846).

A medicine created from the medicines screen lost its `egs_tax_code`: the request schema had no such field, so the
value was dropped before the row was written. Every receipt built from that row then either fell back to the barcode
(GS1) or, for a medicine with no GTIN barcode, was refused outright with "has no ETA item code".

These tests go through the real API - create the medicine, ring the sale, build the receipt from the stored row - the
way the defect reached production. Building the medicine row by hand would hide it, which is how it stayed hidden.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_egs_1846_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'egs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import joinedload  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, SystemSetting  # noqa: E402
from app.modules.finance.einvoice import ReceiptBuildError, build_sale_receipt  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SETTINGS = {
    "tax_number": "EG-774-552-901",
    "pharmacy_name_ar": "صيدلية الاختبار",
    "pharmacy_name_en": "Test Pharmacy",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main street",
    "eta_branch_building": "12",
}
CFG = load_config(SETTINGS, env={})


def first_item(node):
    """The first receipt line in the document, wherever the builder nests its lines."""
    if isinstance(node, dict):
        if "itemType" in node and "itemCode" in node:
            return node
        for value in node.values():
            found = first_item(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = first_item(value)
            if found is not None:
                return found
    return None


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class EgsTaxCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for key, value in SETTINGS.items():
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                if row:
                    row.value = value
                else:
                    db.add(SystemSetting(key=key, value=value))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        # a sale needs an open shift on the branch, the same as the screen does
        assert cls.c.post("/api/shifts/open", headers=cls.h,
                          json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def create(self, name, barcode, egs=None):
        body = {"name_en": name, "name_ar": name, "barcode": barcode, "purchase_price": 10, "selling_price": 15,
                "initial_quantity": 20, "batch_number": f"B-{name}", "expiry_date": "2028-01-01"}
        if egs is not None:
            body["egs_tax_code"] = egs
        r = self.c.post("/api/medicines", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def stored(self, medicine_id):
        db = SessionLocal()
        try:
            return db.get(Medicine, medicine_id)
        finally:
            db.close()

    def receipt_line_for(self, medicine_id):
        """Ring a real sale for this medicine and build the receipt ETA would receive for it."""
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": medicine_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale_id = r.json()["id"]
        db = SessionLocal()
        try:
            sale = (db.query(Sale)
                    .options(joinedload(Sale.items).joinedload(SaleItem.medicine))
                    .filter(Sale.id == sale_id).first())
            doc = build_sale_receipt(sale, CFG, SETTINGS, previous_uuid="")
        finally:
            db.close()
        return first_item(doc)

    def test_the_create_response_carries_the_code_it_stored(self):
        """The screen reads the created row back from this response: a key missing here empties the field it just saved."""
        body = {"name_en": "EgsCreateResp", "name_ar": "EgsCreateResp", "barcode": "EGSCRESP-1846",
                "purchase_price": 10, "selling_price": 15, "initial_quantity": 5,
                "batch_number": "B-CR", "expiry_date": "2028-01-01", "egs_tax_code": "EG-674859545-123456784"}
        r = self.c.post("/api/medicines", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("egs_tax_code"), "EG-674859545-123456784")

    def test_the_code_the_screen_sends_is_stored(self):
        med_id = self.create("EgsStored", "EGSSTORED-1", "EG-100001-0002")
        self.assertEqual(self.stored(med_id).egs_tax_code, "EG-100001-0002",
                         "the ETA code the screen sent has to reach the row, not be dropped on the way")

    def test_a_code_without_the_eg_prefix_is_refused_on_create(self):
        r = self.c.post("/api/medicines", headers=self.h, json={
            "name_en": "BadPrefix", "name_ar": "BadPrefix", "barcode": "BADPREFIX-1",
            "purchase_price": 10, "selling_price": 15, "egs_tax_code": "100001-0002"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "medicine_egs_code_invalid", r.text)

    def test_a_code_without_the_eg_prefix_is_refused_on_edit(self):
        med_id = self.create("BadPrefixEdit", "BADPREFIX-2")
        r = self.c.put(f"/api/medicines/{med_id}", headers=self.h, json={"egs_tax_code": "XYZ-1"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "medicine_egs_code_invalid", r.text)
        self.assertEqual(self.stored(med_id).egs_tax_code or "", "", "a refused code is not written")

    def test_the_edit_saves_the_code(self):
        med_id = self.create("EgsEdit", "EGSEDIT-1")
        r = self.c.put(f"/api/medicines/{med_id}", headers=self.h, json={"egs_tax_code": "EG-100001-0009"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stored(med_id).egs_tax_code, "EG-100001-0009")

    def test_an_egs_only_medicine_builds_a_receipt(self):
        """No GTIN barcode and a registered ETA code: the receipt has to be buildable, not refused."""
        med_id = self.create("EgsOnly", "EGSONLY-1846", "EG-100001-0003")
        try:
            line = self.receipt_line_for(med_id)
        except ReceiptBuildError as exc:
            self.fail(f"a medicine with a registered ETA code was refused: {exc}")
        self.assertEqual(line["itemType"], "EGS", line)
        self.assertEqual(line["itemCode"], "EG-100001-0003", line)

    def test_a_medicine_with_both_sends_the_egs_code(self):
        """The code the owner registered with the tax authority represents the item; the barcode is the fallback."""
        med_id = self.create("Both", "6221234567890", "EG-100001-0002")
        line = self.receipt_line_for(med_id)
        self.assertEqual(line["itemType"], "EGS", line)
        self.assertEqual(line["itemCode"], "EG-100001-0002", line)

    def test_a_gs1_only_medicine_still_sends_the_barcode(self):
        med_id = self.create("Gs1Only", "6221234567891")
        line = self.receipt_line_for(med_id)
        self.assertEqual(line["itemType"], "GS1", line)
        self.assertEqual(line["itemCode"], "6221234567891", line)

    def test_the_stored_code_comes_back_in_the_medicines_list(self):
        """The screen has to see what it saved: a code the API stores but never returns looks lost all over again."""
        med_id = self.create("EgsListed", "EGSLIST-1846", "EG-100001-0008")
        r = self.c.get("/api/medicines", headers=self.h, params={"q": "EgsListed", "limit": 50})
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        rows = rows.get("items", rows) if isinstance(rows, dict) else rows
        mine = [row for row in rows if row.get("id") == med_id]
        self.assertTrue(mine, "the medicine is not in its own list")
        self.assertEqual(mine[0].get("egs_tax_code"), "EG-100001-0008")

    def test_the_code_comes_back_on_the_barcode_lookup(self):
        """The till scans a barcode and gets the row back: that row is where the receipt's item code comes from."""
        self.create("EgsScanned", "EGSSCAN-1846", "EG-100001-0011")
        r = self.c.get("/api/medicines/barcode/EGSSCAN-1846", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("egs_tax_code"), "EG-100001-0011")

    def test_an_edit_returns_the_new_code_and_a_medicine_without_one_returns_empty(self):
        med_id = self.create("EgsEditRead", "EGSEDIT-1846", "EG-100001-0009")
        r = self.c.put(f"/api/medicines/{med_id}", headers=self.h, json={"egs_tax_code": "EG-100001-0010"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("egs_tax_code"), "EG-100001-0010")
        self.assertEqual(self.stored(med_id).egs_tax_code, "EG-100001-0010")
        # an empty string, not None: the form binds a text field, and a missing key clears what the person typed
        plain = self.create("EgsNone", "EGSNONE-1846")
        r = self.c.get("/api/medicines/barcode/EGSNONE-1846", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("egs_tax_code"), "")
        self.assertEqual(plain, r.json()["id"])
