"""Medicine edits and manual batches: blank names/barcodes are refused, prices are rounded to piastres,
a manual batch needs a real branch/supplier and cannot reuse an active batch number."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medwrites_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medwrites.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=300)).isoformat()


class MedicineWrites(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).first()
            cls.mid = med.id
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id
            cls.sup = db.query(Supplier.id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def put(self, **body):
        return self.c.put(f"/api/medicines/{self.mid}", headers=self.h, json=body)

    def batch(self, **kw):
        body = {"medicine_id": self.mid, "branch_id": self.branch, "batch_number": "MW-1", "expiry_date": EXPIRY,
                "quantity": 5, "purchase_price": 10}
        body.update(kw)
        return self.c.post("/api/medicines/batches", headers=self.h, json=body)

    def test_blank_name_or_barcode_refused_on_update(self):
        for field in ("name_en", "name_ar", "barcode"):
            self.assertEqual(self.put(**{field: "   "}).status_code, 422, field)

    def test_update_trims_text(self):
        r = self.put(name_en="  Panadol Trim  ", barcode=" 9990001112223 ")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name_en"], "Panadol Trim")
        self.assertEqual(r.json()["barcode"], "9990001112223")

    def test_update_rounds_prices_to_piastres(self):
        r = self.put(purchase_price=10.005, selling_price=12.345)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["purchase_price"], 10.01)
        self.assertEqual(r.json()["selling_price"], 12.35)

    def test_create_with_stock_needs_existing_branch(self):
        body = {"name_en": "Ghost Branch Med", "name_ar": "دواء", "barcode": "GBM-1", "category": "x",
                "dosage_form": "Tablet", "purchase_price": 1, "selling_price": 2, "initial_quantity": 5, "branch_id": 999999}
        r = self.c.post("/api/medicines", headers=self.h, json=body)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "branch_not_found"), r.text)
        # nothing was created
        self.assertEqual(self.c.get("/api/medicines/barcode/GBM-1", headers=self.h).status_code, 404)

    def test_csv_import_rounds_prices_to_piastres(self):
        csv_bytes = "barcode,name_en,purchase_price,selling_price\nCSV-R-1,Rounded,10.005,12.345\n".encode()
        r = self.c.post("/api/medicines/import/csv", files={"file": ("m.csv", csv_bytes, "text/csv")}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        got = self.c.get("/api/medicines/barcode/CSV-R-1", headers=self.h).json()
        self.assertEqual((got["purchase_price"], got["selling_price"]), (10.01, 12.35))

    def test_csv_import_audits_price_change_and_reactivates(self):
        from app.models import AuditLog
        self.c.post("/api/medicines/import/csv", headers=self.h,
                    files={"file": ("m.csv", b"barcode,name_en,purchase_price,selling_price\nCSV-A-1,Aud,5,8\n", "text/csv")})
        mid = self.c.get("/api/medicines/barcode/CSV-A-1", headers=self.h).json()["id"]
        db = SessionLocal()
        try:
            db.query(Medicine).filter(Medicine.id == mid).update({"is_active": False})
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/medicines/import/csv", headers=self.h,
                        files={"file": ("m.csv", b"barcode,name_en,purchase_price,selling_price\nCSV-A-1,Aud,6,9\n", "text/csv")})
        self.assertEqual((r.status_code, r.json()["reactivated"]), (200, 1), r.text)
        db = SessionLocal()
        try:
            self.assertTrue(db.query(Medicine).filter(Medicine.id == mid).first().is_active)
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "MEDICINE_PRICE_CHANGED", AuditLog.entity_id == str(mid)).count(), 1)
        finally:
            db.close()

    def test_batch_on_inactive_medicine_refused(self):
        db = SessionLocal()
        try:
            m = Medicine(name_en="Off", name_ar="موقوف", barcode="OFF-1", category="x", dosage_form="Tablet",
                         purchase_price=1, selling_price=2, min_stock=1, is_active=False)
            db.add(m)
            db.commit()
            mid = m.id
        finally:
            db.close()
        r = self.batch(medicine_id=mid, batch_number="OFF-B")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "medicine_inactive"), r.text)

    def test_batch_needs_existing_branch_and_supplier(self):
        self.assertEqual(self.batch(branch_id=999999, batch_number="MW-2").status_code, 404)
        self.assertEqual(self.batch(supplier_id=999999, batch_number="MW-3").status_code, 404)

    def test_batch_number_blank_or_duplicate_refused(self):
        self.assertEqual(self.batch(batch_number="   ").status_code, 422)
        self.assertEqual(self.batch(batch_number="MW-DUP").status_code, 200)
        r = self.batch(batch_number=" MW-DUP ")
        self.assertEqual(r.status_code, 400, r.text)


if __name__ == "__main__":
    unittest.main()
