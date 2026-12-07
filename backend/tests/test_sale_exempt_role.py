"""Marking a line VAT-exempt is the pharmacist's or the owner's decision, and the server refuses it from anyone else.

The till hides the control from the cashier, but hiding a control is not protection: the same request can be sent by
hand. This pins the server's own answer (#1683).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exemptrole_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'role.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123")}


class ExemptRoleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Plain Med", name_ar="دواء معفى", barcode="EX-ROLE", purchase_price=60.0,
                           selling_price=100.0, min_stock=0, egs_tax_code="EG-100001-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="B-ROLE", quantity=50,
                                 purchase_price=60.0, selling_price=100.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (user, password) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"],
                          json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        cls.c.put("/api/settings", headers=cls.h["admin"], json={"settings": {
            "eta_rin": "123456789", "tax_number": "123456789", "eta_pos_serial": "POS-1", "eta_branch_code": "0",
            "eta_branch_governorate": "IS", "eta_branch_region_city": "Ismailia", "eta_branch_building": "1",
            "eta_branch_street": "Test street", "eta_activity_code": "477301"}})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, role, exempt):
        item = {"medicine_id": self.med, "quantity": 1}
        if exempt:
            item["tax_exempt"] = True
        return self.c.post("/api/sales", headers=self.h[role], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "items": [item]})

    def test_the_cashier_cannot_mark_a_line_exempt(self):
        r = self.sell("assistant", exempt=True)
        self.assertEqual(r.status_code, 403, r.text[:300])
        self.assertEqual(r.json().get("detail", {}).get("code") if isinstance(r.json().get("detail"), dict) else None,
                         "tax_exempt_forbidden", r.text[:300])

    def test_the_cashier_sells_the_same_line_taxed(self):
        r = self.sell("assistant", exempt=False)
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertFalse(r.json()["items"][0]["tax_exempt"])

    def test_the_pharmacist_can_mark_it(self):
        r = self.sell("pharmacist", exempt=True)
        self.assertEqual(r.status_code, 200, r.text[:300])
        line = r.json()["items"][0]
        self.assertTrue(line["tax_exempt"])
        self.assertAlmostEqual(line["tax_amount"], 0.00, places=2)


if __name__ == "__main__":
    unittest.main()
