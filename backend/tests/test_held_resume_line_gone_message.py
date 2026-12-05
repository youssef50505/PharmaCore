"""A held cart whose medicine was switched off can never resume. The refusal has to name the medicine and tell
the pharmacist the drawer has to be cleared and rung again, or the till is a dead end: the same tap, the same
error, and a customer waiting. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_heldgone_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class HeldResumeLineGoneMessage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.med_name = med.id, med.name_en
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "pharmacist", "password": "pharma123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _hold(self):
        r = self.c.post("/api/held-invoices", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": 1}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_the_refusal_names_the_medicine_and_says_to_clear_the_drawer(self):
        held_id = self._hold()
        db = SessionLocal()
        try:
            med = db.get(Medicine, self.med_id)
            med.is_active = False
            db.commit()
        finally:
            db.close()
        try:
            res = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.h)
            self.assertEqual(res.status_code, 409, res.text)
            body = res.json()
            self.assertEqual(body["code"], "held_invoice_line_gone")
            detail = body["detail"]
            self.assertIn(self.med_name, detail, "the refusal must name the medicine the pharmacist has to re-ring")
            self.assertIn("Discard the held invoice", detail, "the pharmacist is not told the cart has to be cleared")
            self.assertIn("احذف الفاتورة المعلقة", detail, "the Arabic till must carry the same instruction")
        finally:
            db = SessionLocal()
            try:
                med = db.get(Medicine, self.med_id)
                med.is_active = True
                db.commit()
            finally:
                db.close()

    def test_a_line_whose_medicine_row_is_gone_still_gets_a_usable_refusal(self):
        # a cart parked before the row disappeared (a merge, a restore from an older backup): nothing to name
        import json as _json

        from app.models import HeldInvoice

        db = SessionLocal()
        try:
            row = HeldInvoice(branch_id=1, status="held", payload=_json.dumps({
                "branch_id": 1, "payment_method": "cash", "amount_paid": 0,
                "items": [{"medicine_id": 999999, "quantity": 1, "unit": "box", "unit_price": 10}],
            }), created_by=1)
            db.add(row)
            db.commit()
            held_id = row.id
        finally:
            db.close()
        res = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.h)
        self.assertEqual(res.status_code, 409, res.text)
        detail = res.json()["detail"]
        self.assertIn("#999999", detail, "with the row gone the line is named by its id, not left blank")
        self.assertIn("Discard the held invoice", detail)


if __name__ == "__main__":
    unittest.main()
