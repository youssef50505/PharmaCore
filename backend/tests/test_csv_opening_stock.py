"""Opening stock from a CSV: quantity + expiry (+ batch) columns create one batch and one stock movement per row.
A quantity without an expiry date is refused, never defaulted. Existing medicines gain stock only when asked."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_openstock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'openstock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

FUT = (date.today() + timedelta(days=400)).isoformat()
HD = "barcode,name_en,name_ar,purchase_price,selling_price,quantity,expiry_date,batch_number\n"


class OpeningStockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        sec.clear_failed_logins("login:admin")
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        from app.core.guards import export_guard
        export_guard.reset()

    # -- helpers
    def old(self, text, **q):
        return self.c.post("/api/medicines/import/csv", params=q, files={"file": ("m.csv", text.encode("utf-8-sig"), "text/csv")}, headers=self.h)

    def new(self, step, text, **form):
        return self.c.post(f"/api/catalog/import/catalog/{step}", files={"file": ("f.csv", text.encode("utf-8-sig"), "text/csv")},
                           data=form, headers=self.h)

    def new_apply(self, text, **form):
        rep = self.new("preview", text, **form).json()
        return self.new("apply", text, expected_sha256=rep["file_sha256"], **form)

    def stock(self, barcode):
        db = SessionLocal()
        try:
            m = db.query(Medicine).filter(Medicine.barcode == barcode).first()
            if not m:
                return None
            bs = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == m.id).all()
            mv = db.query(StockMovement).filter(StockMovement.medicine_id == m.id).all()
            return {"batches": [(b.quantity, b.expiry_date.isoformat(), b.batch_number, b.status) for b in bs],
                    "moves": [(x.movement_type, x.quantity_change) for x in mv]}
        finally:
            db.close()

    # -- old importer (Medicines page, "Import CSV")
    def test_old_importer_creates_batch_and_movement(self):
        r = self.old(HD + f"OS-OLD1,Aspirin,اسبرين,5,8,40,{FUT},LOT7\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["stock_units"], 40)
        s = self.stock("OS-OLD1")
        self.assertEqual(s["batches"], [(40, FUT, "LOT7", "active")])
        self.assertEqual(s["moves"], [("adjustment_in", 40)])

    def test_old_importer_without_stock_columns_still_works_and_adds_no_batch(self):
        r = self.old("barcode,name_en,name_ar,purchase_price,selling_price\nOS-OLD2,Plain,عادي,1,2\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stock("OS-OLD2"), {"batches": [], "moves": []})

    def test_old_importer_quantity_without_expiry_is_refused_in_arabic_and_english(self):
        r = self.old(HD + "OS-OKROW,Fine,تمام,1,2,,,\nOS-NOEXP,No expiry,بدون,1,2,10,,\n")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "csv_expiry_missing")
        self.assertIn("Row 3", r.text)
        self.assertIn("السطر 3", r.text)
        self.assertIsNone(self.stock("OS-OKROW"), "nothing is imported when one row is refused")
        self.assertIsNone(self.stock("OS-NOEXP"))

    def test_old_importer_bad_expiry_and_bad_quantity_are_refused(self):
        r = self.old(HD + f"OS-BADD,A,ا,1,2,5,not-a-date,\n")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "csv_expiry_invalid"))
        r = self.old(HD + f"OS-BADQ,A,ا,1,2,2.5,{FUT},\n")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "csv_quantity_invalid"))
        r = self.old(HD + f"OS-BADQ,A,ا,1,2,-3,{FUT},\n")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "csv_quantity_invalid"))

    def test_old_importer_existing_medicine_gets_no_stock_unless_asked(self):
        self.assertEqual(self.old("barcode,name_en,name_ar,purchase_price,selling_price\nOS-EX1,Old,قديم,1,2\n").status_code, 200)
        r = self.old(HD + f"OS-EX1,Old,قديم,1,2,25,{FUT},OLD-LOT\n")
        self.assertEqual(r.json()["stock_skipped_existing"], 1)
        self.assertEqual(self.stock("OS-EX1")["batches"], [])
        r = self.old(HD + f"OS-EX1,Old,قديم,1,2,25,{FUT},NEWLOT\n", add_stock_to_existing="true")
        self.assertEqual(r.json()["stock_units"], 25)
        self.assertEqual(self.stock("OS-EX1")["batches"], [(25, FUT, "NEWLOT", "active")])

    def test_old_importer_arabic_headers_and_day_first_date(self):
        d = date.today() + timedelta(days=500)
        text = ("barcode,name_en,name_ar,purchase_price,selling_price,الكمية,تاريخ الصلاحية,رقم التشغيلة\n"
                + f"OS-AR1,Arab,عربي,1,2,12,{d.day:02d}/{d.month:02d}/{d.year},AR-LOT\n")
        self.assertEqual(self.old(text).status_code, 200)
        self.assertEqual(self.stock("OS-AR1")["batches"][0][:2], (12, d.isoformat()))

    # -- new importer (catalog import)
    def test_catalog_import_creates_batch_and_movement_and_reports_units(self):
        r = self.new_apply(HD + f"OS-NEW1,Cetamol,سيتامول,5,8,60,{FUT},B1\n")
        self.assertEqual(r.status_code, 200, r.text)
        st = r.json()["stats"]
        self.assertEqual((st["opening_units"], st["opening_batches"]), (60, 1))
        self.assertEqual(self.stock("OS-NEW1"), {"batches": [(60, FUT, "B1", "active")], "moves": [("adjustment_in", 60)]})

    def test_catalog_import_preview_shows_units_and_writes_nothing(self):
        rep = self.new("preview", HD + f"OS-NEW2,Preview,معاينة,5,8,30,{FUT},L1\n").json()
        self.assertEqual(rep["items"][0]["opening_stock"], {"units": 30, "lots": 1})
        self.assertIsNone(self.stock("OS-NEW2"))

    def test_catalog_import_quantity_without_expiry_is_a_row_error_and_other_rows_still_import(self):
        text = HD + f"OS-GOOD,Good,جيد,1,2,5,{FUT},L1\nOS-BAD,Bad,سيء,1,2,9,,\n"
        rep = self.new("preview", text).json()
        bad = [i for i in rep["items"] if i["action"] == "error"]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["lines"], [3])
        self.assertEqual(bad[0]["issues"][0]["code"], "missing_expiry")
        r = self.new("apply", text, expected_sha256=rep["file_sha256"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stock("OS-GOOD")["batches"][0][0], 5)
        self.assertIsNone(self.stock("OS-BAD"))

    def test_catalog_import_without_stock_columns_adds_no_batch(self):
        r = self.new_apply("barcode,name_en,name_ar,official_price\nOS-NEW3,Plain,عادي,10\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stock("OS-NEW3"), {"batches": [], "moves": []})

    def test_catalog_import_existing_medicine_gets_no_stock_by_default_and_a_warning(self):
        self.assertEqual(self.new_apply("barcode,name_en,name_ar,official_price\nOS-EX2,Exists,موجود,10\n").status_code, 200)
        rep = self.new("preview", HD + f"OS-EX2,Exists,موجود,5,8,40,{FUT},E1\n").json()
        codes = [i["code"] for it in rep["items"] for i in it["issues"]]
        self.assertIn("stock_not_added", codes)
        self.new("apply", HD + f"OS-EX2,Exists,موجود,5,8,40,{FUT},E1\n", expected_sha256=rep["file_sha256"])
        self.assertEqual(self.stock("OS-EX2")["batches"], [])

    def test_catalog_import_existing_medicine_gets_a_new_batch_when_ticked(self):
        self.assertEqual(self.new_apply("barcode,name_en,name_ar,official_price\nOS-EX3,Exists3,موجود3,10\n").status_code, 200)
        r = self.new_apply(HD + f"OS-EX3,Exists3,موجود3,5,8,40,{FUT},N1\n", add_stock_to_existing="true")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stock("OS-EX3")["batches"], [(40, FUT, "N1", "active")])

    def test_catalog_import_two_lots_of_one_medicine_make_two_batches(self):
        f2 = (date.today() + timedelta(days=800)).isoformat()
        r = self.new_apply(HD + f"OS-LOT,Lots,دفعات,5,8,10,{FUT},L1\nOS-LOT,Lots,دفعات,5,8,20,{f2},L2\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(sorted(self.stock("OS-LOT")["batches"]), sorted([(10, FUT, "L1", "active"), (20, f2, "L2", "active")]))

    def test_catalog_import_past_expiry_is_stored_expired_with_a_warning(self):
        past = (date.today() - timedelta(days=30)).isoformat()
        rep = self.new("preview", HD + f"OS-OLDX,Old,قديم,5,8,10,{past},P1\n").json()
        self.assertIn("expiry_in_past", [i["code"] for it in rep["items"] for i in it["issues"]])
        self.new("apply", HD + f"OS-OLDX,Old,قديم,5,8,10,{past},P1\n", expected_sha256=rep["file_sha256"])
        self.assertEqual(self.stock("OS-OLDX")["batches"][0][3], "expired")

    def test_same_file_twice_is_warned_and_refused_until_confirmed(self):
        text = HD + f"OS-DUP,Twice,مرتين,5,8,50,{FUT},D1\n"
        first = self.new_apply(text)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.stock("OS-DUP")["batches"], [(50, FUT, "D1", "active")])
        rep = self.new("preview", text, add_stock_to_existing="true").json()
        self.assertEqual(rep["already_applied"]["run_id"], first.json()["run_id"])
        self.assertIn("file_already_applied", [i["code"] for it in rep["items"] for i in it["issues"]])
        refused = self.new("apply", text, expected_sha256=rep["file_sha256"], add_stock_to_existing="true")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["detail"]["code"], "duplicate_file")
        self.assertEqual(self.stock("OS-DUP")["batches"], [(50, FUT, "D1", "active")], "nothing was added by the refused apply")
        ok = self.new("apply", text, expected_sha256=rep["file_sha256"], add_stock_to_existing="true", confirm_duplicate="true")
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.stock("OS-DUP")["batches"], [(100, FUT, "D1", "active")], "confirmed: same lot adds up")

    def test_old_importer_treats_a_padded_gtin_as_the_same_medicine(self):
        hd = "barcode,name_en,name_ar,purchase_price,selling_price\n"
        self.assertEqual(self.old(hd + "6221009990017,Gtin Med,جتن,5,8\n").status_code, 200)
        r = self.old(hd + "06221009990017,Gtin Med Renamed,جتن,6,9\n")  # the carton GTIN-14 of the same pack
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["created"], r.json()["updated"]), (0, 1))
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Medicine).filter(Medicine.barcode.in_(["6221009990017", "06221009990017"])).count(), 1)
        finally:
            db.close()

    def test_old_importer_refuses_one_gtin_twice_in_different_forms(self):
        hd = "barcode,name_en,name_ar,purchase_price,selling_price\n"
        r = self.old(hd + "6221009990024,A,ا,1,2\n06221009990024,B,ب,1,2\n")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "csv_duplicate_barcode")

    def test_a_file_without_stock_can_be_applied_twice_without_confirmation(self):
        text = "barcode,name_en,name_ar,official_price\nOS-NS,NoStock,بدون,10\n"
        self.assertEqual(self.new_apply(text).status_code, 200)
        rep = self.new("preview", text).json()
        self.assertIsNone(rep["already_applied"])

    def test_template_has_the_stock_columns(self):
        r = self.c.get("/api/catalog/import/template/catalog", headers=self.h)
        head = r.content.decode("utf-8-sig").splitlines()[0].split(",")
        self.assertEqual(head[-3:], ["quantity", "expiry_date", "batch_number"])


if __name__ == "__main__":
    unittest.main()
