"""A line whose medicine was stopped while it sat in the cart (#1471).

The till refuses it as "Medicine #N not found", which reads as a barcode that never existed: the pharmacist goes
looking for a typo in a line the screen is showing them. The refusal has to name the item and say the way out -
take it off the invoice, or put it back on sale - and the till has to be able to show that sentence whole.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inactive_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'inact.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InactiveLineRefusal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.stopped_id = db.query(MedicineBatch).filter(MedicineBatch.branch_id == 1,
                                                           MedicineBatch.quantity > 0).first().medicine_id
            cls.live_id = (db.query(MedicineBatch).filter(MedicineBatch.branch_id == 1, MedicineBatch.quantity > 0,
                                                         MedicineBatch.medicine_id != cls.stopped_id).first().medicine_id)
            cls.stopped_name = db.get(Medicine, cls.stopped_id).name_en
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self, medicine_id):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": medicine_id, "quantity": 1}],
        })

    def test_a_stopped_medicine_is_refused_by_name_with_the_way_out(self):
        self.assertEqual(self._sell(self.live_id).status_code, 200, "an active line still sells")
        r = self.c.delete(f"/api/medicines/{self.stopped_id}", headers=self.h)
        self.assertIn(r.status_code, (200, 204), r.text)
        got = self._sell(self.stopped_id)
        self.assertNotEqual(got.status_code, 200, "a stopped medicine cannot be sold")
        body = got.json()
        self.assertEqual(body.get("code"), "medicine_inactive", body)
        detail = body.get("detail") or ""
        self.assertIn(self.stopped_name, detail, "the refusal names the item on the line")
        self.assertIn("شيله من الفاتورة", detail, "and says the way out, in Arabic first")
        self.assertIn("رجّعه للبيع", detail, detail)
