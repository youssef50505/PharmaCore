"""Controlled medicines on a sale: the till blocks the sale without prescription details and stores them with the sale."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ctrlsale_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ctrlsale.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ControlledDispensing, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

RX = {"prescription_no": "RX-1", "patient_name": "Ali Hassan", "patient_national_id": "29001010101010",
      "prescriber_name": "Dr Sara", "prescriber_license": "L-77"}


class ControlledSaleCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            meds = db.query(Medicine).filter(Medicine.requires_prescription == False).limit(2).all()  # noqa: E712
            cls.plain_id, cls.ctrl_id = meds[0].id, meds[1].id
            meds[1].controlled_class = "narcotic"
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, items, **extra):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": m, "quantity": 1} for m in items]}
        body.update(extra)
        return self.c.post("/api/sales", headers=self.h, json=body)

    def test_plain_sale_needs_no_prescription(self):
        self.assertEqual(self.sell([self.plain_id]).status_code, 200)

    def test_controlled_line_without_prescription_is_blocked_and_leaves_nothing(self):
        with SessionLocal() as db:
            before = db.query(ControlledDispensing).count()
        r = self.sell([self.ctrl_id])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "controlled_prescription_required")
        with SessionLocal() as db:
            self.assertEqual(db.query(ControlledDispensing).count(), before)

    def test_controlled_line_with_prescription_is_stored_and_echoed(self):
        r = self.sell([self.ctrl_id, self.plain_id], controlled_dispensing={str(self.ctrl_id): RX})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(len(sale["controlled_dispensing"]), 1)
        self.assertEqual(sale["controlled_dispensing"][0]["prescription_no"], "RX-1")
        # The demo sells this medicine all month, so the register's default page (200 rows) is full of seeded
        # movements and the invoice just rung is not on it. Read the register for today, where this sale is.
        today = clock.today().isoformat()
        reg = self.c.get(f"/api/controlled/register?medicine_id={self.ctrl_id}&date_from={today}&date_to={today}",
                         headers=self.h).json()
        mine = [e for e in reg["entries"] if e["reference_id"] == sale["id"]]
        self.assertTrue(mine and not mine[0]["missing_prescription"])

    def test_bad_national_id_is_rejected(self):
        bad = dict(RX, patient_national_id="123")
        self.assertEqual(self.sell([self.ctrl_id], controlled_dispensing={str(self.ctrl_id): bad}).status_code, 422)

    def test_arabic_digit_id_is_stored_as_ascii_and_blank_fields_are_refused(self):
        for field in ("prescription_no", "patient_name", "prescriber_name"):
            blank = dict(RX, **{field: "   "})
            self.assertEqual(self.sell([self.ctrl_id], controlled_dispensing={str(self.ctrl_id): blank}).status_code, 422, field)
        arabic = dict(RX, patient_national_id="٢٩٠٠١٠١١٢٣٤٥٦٧")
        r = self.sell([self.ctrl_id], controlled_dispensing={str(self.ctrl_id): arabic})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["controlled_dispensing"][0]["patient_national_id"], "29001011234567")

    def test_capture_for_non_controlled_or_absent_medicine_is_rejected(self):
        r = self.sell([self.plain_id], controlled_dispensing={str(self.plain_id): RX})
        self.assertEqual(r.json()["code"], "medicine_not_controlled")
        r = self.sell([self.plain_id], controlled_dispensing={str(self.ctrl_id): RX})
        self.assertEqual(r.json()["code"], "medicine_not_in_sale")


if __name__ == "__main__":
    unittest.main()
