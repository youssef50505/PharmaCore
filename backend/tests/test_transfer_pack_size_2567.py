"""A tablet is only a tablet if the medicine says how many go in a box (#2567).

A medicine saved with no pack size stores strips_per_box 1 and tablets_per_strip 1, so "one tablet" is one box: a
tablet transfer took a whole box off the shelf, delivered a whole box and was valued at a whole box's cost. The till
already refused that movement; the transfer path accepted it. Now both say the same sentence.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pack_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pack.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransferPackSize(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # no strips_per_box / tablets_per_strip: the shop never filled the pack size in
            bare = Medicine(name_en="PANDOL", name_ar="بنادول", barcode="QC-NOPACK", purchase_price=40.0,
                            selling_price=100.0, min_stock=0)
            # 3 strips of 10 tablets: a tablet is a thirtieth of a box
            packed = Medicine(name_en="AMOXIL", name_ar="أموكسيل", barcode="QC-PACK", purchase_price=40.0,
                              selling_price=100.0, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add_all([bare, packed])
            db.add(Supplier(name_en="Nile Pharma", name_ar="النيل فارما", phone="01000000009", address="Cairo"))
            db.add(Branch(name_en="Second Branch", name_ar="فرع تاني", code="BR-2", is_main=False))
            db.commit()
            cls.bare_id, cls.packed_id = bare.id, packed.id
            cls.supplier_id = db.query(Supplier).filter(Supplier.phone == "01000000009").one().id
            cls.branch_id = db.query(Branch).filter(Branch.code == "BR-2").one().id
        finally:
            db.close()
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}
        cls.c.put("/api/settings", headers=cls.h, json={"settings": {"tax_rate": "14"}})
        cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        for med_id in (cls.bare_id, cls.packed_id):
            cls._buy(med_id, 3)

    @classmethod
    def _buy(cls, med_id, qty):
        po = cls.c.post("/api/purchases", headers=cls.h, json={
            "supplier_id": cls.supplier_id, "branch_id": 1,
            "items": [{"medicine_id": med_id, "quantity_ordered": qty, "unit_cost": 40}],
        }).json()
        row = next(p for p in cls.c.get("/api/purchases", headers=cls.h, params={"limit": 20}).json() if p["id"] == po["id"])
        cls.c.post(f"/api/purchases/{po['id']}/receive", headers=cls.h, json={"items": [{
            "item_id": row["items"][0]["id"], "quantity_received": qty, "batch_number": "P-1",
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat(),
        }]})

    def ship(self, med_id, qty, unit):
        return self.c.post("/api/transfers/ship", headers=self.h, json={
            "from_branch_id": 1, "to_branch_id": self.branch_id, "medicine_id": med_id, "quantity": qty, "unit": unit,
        })

    def available(self, med_id):
        row = next((r for r in self.c.get("/api/medicines?branch_id=1", headers=self.h).json()
                    if r.get("id") == med_id), None)
        return (row or {}).get("available_quantity")

    def test_a_tablet_transfer_is_refused_when_the_pack_size_is_unknown(self):
        before = self.available(self.bare_id)
        r = self.ship(self.bare_id, 1, "tablet")
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertEqual(body.get("code"), "quantity_invalid")
        # the same shape the till uses: the Arabic sentence naming the medicine, the English one in brackets
        self.assertIn("بنادول", body.get("detail", ""))
        self.assertIn("This medicine is not sold by tablet.", body.get("detail", ""))
        self.assertEqual(self.available(self.bare_id), before, "a refused transfer must not move stock")
        self.assertEqual(self.c.get("/api/transfers/in-transit", headers=self.h).json(), [])

    def test_a_tablet_transfer_still_works_when_the_pack_size_is_known(self):
        r = self.ship(self.packed_id, 10, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.c.get("/api/transfers/in-transit", headers=self.h).json()
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["quantity_boxes"], 0.333, places=3)
        self.c.post(f"/api/transfers/{rows[0]['id']}/receive", headers=self.h)
