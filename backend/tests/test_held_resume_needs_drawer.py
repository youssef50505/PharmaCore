"""A parked cart is only resumed into an open drawer: a resume with no shift open would burn the cart, since the sale
that follows it is refused for the same reason."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_helddrawer_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from support import login_headers  # noqa: E402


class HeldResumeNeedsDrawerTests(unittest.TestCase):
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
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]

    def setUp(self):
        # a failed case must not leave an open shift behind for the next one
        s = SessionLocal()
        try:
            for shift in s.query(Shift).filter(Shift.status == "open").all():
                expected = shift_figures(s, shift)["expected_cash"]
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.pharm, json={"counted_cash": float(expected)})
        finally:
            s.close()
        self.register = self.c.post("/api/registers", headers=self.admin,
                                    json={"branch_id": 1, "name": f"Till {id(self)}"}).json()["id"]

    def open_drawer(self, opening=500):
        r = self.c.post("/api/shifts/open", headers=self.pharm,
                        json={"branch_id": 1, "register_id": self.register, "opening_cash": opening})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def close_drawer(self, shift_id):
        s = SessionLocal()
        try:
            expected = shift_figures(s, s.get(Shift, shift_id))["expected_cash"]
        finally:
            s.close()
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.pharm, json={"counted_cash": float(expected)})
        self.assertEqual(r.status_code, 200, r.text)

    def hold(self):
        r = self.c.post("/api/held-invoices", headers=self.pharm, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit_price": float(self.price)}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def held_status(self, held_id):
        from app.models import HeldInvoice
        s = SessionLocal()
        try:
            return s.get(HeldInvoice, held_id).status
        finally:
            s.close()

    def test_resume_with_no_drawer_open_is_refused_and_the_cart_stays_held(self):
        shift_id = self.open_drawer()
        held = self.hold()
        self.close_drawer(shift_id)

        r = self.c.post(f"/api/held-invoices/{held['id']}/resume", headers=self.pharm)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "shift_required")
        self.assertEqual(self.held_status(held["id"]), "held", "a refused resume must not consume the cart")

        # and once a drawer is open the same cart resumes and bills what the till showed
        self.open_drawer(opening=300)
        again = self.c.post(f"/api/held-invoices/{held['id']}/resume", headers=self.pharm)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(Decimal(str(again.json()["estimate"]["total"])), self.price * 2)
        sale = self.c.post("/api/sales", headers=self.pharm, json=again.json()["sale_payload"])
        self.assertEqual(sale.status_code, 200, sale.text)

    def test_resume_into_an_open_drawer_still_works(self):
        self.open_drawer()
        held = self.hold()
        r = self.c.post(f"/api/held-invoices/{held['id']}/resume", headers=self.pharm)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.held_status(held["id"]), "resumed")


if __name__ == "__main__":
    unittest.main()
