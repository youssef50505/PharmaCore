"""The sale stores the ETA identity it was issued with, and every later read comes from the sale (#2025).

A tax document that has already been handed to a customer may not change its branch code, tax number or POS
serial because someone edited the settings afterwards. The write happens in `create_sale`; the paper and the
payload read the stored values, and the settings govern new sales only.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_freeze_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'freeze.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ISSUED = {
    # two branches exist in the seed, so the branch that owns the unsuffixed keys has to be named (#2025)
    "eta_primary_branch_id": "1",
    "eta_rin": "774552901",
    "eta_pos_serial": "POS-ISSUED",
    "eta_branch_code": "BR-ISSUED",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main",
    "eta_branch_building": "1",
}
LATER = {
    "eta_primary_branch_id": "1",
    "eta_rin": "999999999",
    "eta_pos_serial": "POS-CHANGED",
    "eta_branch_code": "BR-CHANGED",
}


def _put_settings(values):
    with SessionLocal() as db:
        for key, value in values.items():
            row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
            if row is None:
                db.add(SystemSetting(key=key, value=value))
            else:
                row.value = value
        db.commit()


class SaleEtaIdentityIsStored(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            med = Medicine(name_en="Panadol", name_ar="بنادول", barcode="ETA-FREEZE-1",
                           purchase_price=25, selling_price=36.50)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="EF-1", quantity=20, loose_units=0,
                                 purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        _put_settings(ISSUED)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 200}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def stored(self, sale_id):
        with SessionLocal() as db:
            sale = db.query(Sale).filter(Sale.id == sale_id).one()
            return sale.eta_branch_code, sale.eta_tax_number, sale.eta_pos_serial

    def test_the_sale_stores_the_identity_it_was_issued_with(self):
        sale_id = self.sell()
        self.assertEqual(self.stored(sale_id), ("BR-ISSUED", "774552901", "POS-ISSUED"))

    def test_editing_the_settings_never_changes_an_issued_invoice(self):
        sale_id = self.sell()
        _put_settings(LATER)
        try:
            # the stored document keeps all three
            self.assertEqual(self.stored(sale_id), ("BR-ISSUED", "774552901", "POS-ISSUED"))
            # and so does what the till is handed for the reprint
            r = self.c.get(f"/api/einvoice/sales/{sale_id}/payload", headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(body["branch_code"], "BR-ISSUED")
            self.assertEqual(body["rin"], "774552901")
            self.assertEqual(body["pos_serial"], "POS-ISSUED")
        finally:
            _put_settings(ISSUED)

    def test_a_new_sale_after_the_edit_carries_the_new_identity(self):
        _put_settings(LATER)
        try:
            sale_id = self.sell()
            self.assertEqual(self.stored(sale_id), ("BR-CHANGED", "999999999", "POS-CHANGED"))
        finally:
            _put_settings(ISSUED)


if __name__ == "__main__":
    unittest.main()
