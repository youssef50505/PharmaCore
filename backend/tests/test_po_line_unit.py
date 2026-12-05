"""A purchase-order line has to say what its quantity counts.

The order is placed in boxes: receiving books a batch in boxes, and a supplier credit note has always carried boxes.
The line carried only a number, so "20" on a screen could be read as 20 boxes or 20 strips by the person typing it,
and nothing on the order said which. The line now carries its unit, and a unit other than a box is refused until
receiving can convert one.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_po_unit_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'po.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, PurchaseOrder, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class PurchaseOrderLineUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = (db.query(Medicine)
                   .filter(Medicine.requires_prescription == False,  # noqa: E712
                           Medicine.controlled_class == "")
                   .first())
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.sup = cls.c.post("/api/suppliers", headers=cls.admin,
                             json={"name_en": "Unit Supplier", "name_ar": "مورد الوحدة", "phone": "01100002222"}).json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def order(self, **line):
        body = {"medicine_id": self.med_id, "quantity_ordered": 20, "unit_cost": 50.0}
        body.update(line)
        return self.c.post("/api/purchases", headers=self.admin,
                           json={"supplier_id": self.sup["id"], "branch_id": 1, "items": [body]})

    def test_a_line_without_a_unit_is_read_as_boxes(self):
        r = self.order()
        self.assertEqual(r.status_code, 200, r.text)
        listed = self.c.get("/api/purchases", headers=self.admin, params={"limit": 50}).json()
        rows = listed["items"] if isinstance(listed, dict) else listed
        po = next(p for p in rows if p["id"] == r.json()["id"])
        self.assertEqual(po["items"][0]["unit"], "box", po["items"][0])

    def test_the_unit_is_stored_on_the_line(self):
        r = self.order()
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            po = db.get(PurchaseOrder, r.json()["id"])
            self.assertEqual(po.items[0].unit, "box")
        finally:
            db.close()

    def test_an_order_in_strips_is_refused_until_receiving_can_convert_one(self):
        r = self.order(unit="strip")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("box", r.text.lower())


if __name__ == "__main__":
    unittest.main()
