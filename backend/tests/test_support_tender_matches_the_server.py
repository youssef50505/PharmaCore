"""`tests.support.tender` has to agree with the server, not with my arithmetic.

The helper exists so that a test whose subject is not the tax can pay the bill without carrying a rate in its head.
That is only safe if the number it produces is the number the till is charged, so this pins it against the API
itself for nets that land on every side of a rounding boundary.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tender_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tender.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import tender  # noqa: E402

NETS = ["46.00", "68.00", "100.00", "10.05", "0.50", "7.35"]


class TenderMatchesTheServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # this file states the rate it pins instead of riding on whatever the seed writes
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # one medicine per net, priced at it, so the taxable net is the net exactly
            cls.med_ids = {}
            for i, net in enumerate(NETS):
                # Taxable, said out loud: this file pins the helper against a shop at 14%, and the catalogue
                # default is exempt, so the medicine has to declare what the assertion assumes.
                med = Medicine(name_en=f"TENDER-{i}", name_ar="صنف", barcode=f"TEND-{i:02d}", purchase_price=0.5,
                               selling_price=float(Decimal(net)), min_stock=0, egs_tax_code="EG-200002-02",
                               tax_treatment="shop", tax_reason_code="shop_default")
                db.add(med)
                db.flush()
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"TEND-B{i}", quantity=1000,
                                     loose_units=0, initial_quantity=1000, purchase_price=0.5,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
                cls.med_ids[net] = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell_at(self, net):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_ids[net], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json().get("sale", r.json())

    def test_the_helper_equals_what_the_server_charges(self):
        for net in NETS:
            with self.subTest(net=net):
                sale = self.sell_at(net)
                self.assertAlmostEqual(float(sale["subtotal"]), float(net), places=2)
                self.assertAlmostEqual(float(sale["total_amount"]), float(tender(net)), places=2,
                                       msg=f"tender({net}) is not the server's total")
                self.assertAlmostEqual(float(sale["tax_amount"]), float(tender(net) - Decimal(net)), places=2)


if __name__ == "__main__":
    unittest.main()
