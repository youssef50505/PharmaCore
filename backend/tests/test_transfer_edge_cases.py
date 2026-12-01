"""Edge and negative cases on the in-transit transfer flow (ship / receive / cancel / list):
inactive branches, bad quantities, unknown medicine, and the cross-branch permission matrix
(source staff cannot receive, destination staff cannot cancel, uninvolved branch sees nothing).
Isolated temporary SQLite database on the seeded demo data."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tredge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tredge.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransferEdgeCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branches = [b.id for b in db.query(Branch).order_by(Branch.id).all()]
            cls.src, cls.dst, cls.third = cls.branches[0], cls.branches[1], cls.branches[2]
            # seeded staff: pharmacist -> branch 1, inventory (pharmacist role) -> branch 2
            db.add(User(username="ph_third", full_name_en="P3", full_name_ar="ص3",
                        password_hash=hash_password("ph312345"), role="pharmacist", branch_id=cls.third))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for key, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
                            "inventory": ("inventory", "inv123"), "ph_third": ("ph_third", "ph312345")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (key, r.text)
            cls.h[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _stock(self, qty=20):
        """A fresh medicine with stock at the source branch; returns the medicine id."""
        type(self).n += 1
        n = type(self).n
        db = SessionLocal()
        try:
            m = Medicine(name_en=f"EDGE-{n}", name_ar="دواء", barcode=f"EDGE-{n}", category="x",
                         dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.src, batch_number=f"E{n}-0",
                                 expiry_date=clock.today() + timedelta(days=200), quantity=qty,
                                 initial_quantity=qty, purchase_price=3, selling_price=6, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def _ship(self, med, qty=4, frm=None, to=None, who="admin"):
        return self.c.post("/api/transfers/ship", headers=self.h[who],
                           json={"from_branch_id": frm or self.src, "to_branch_id": to or self.dst,
                                 "medicine_id": med, "quantity": qty})

    def _set_active(self, branch_id, flag):
        db = SessionLocal()
        try:
            db.query(Branch).filter(Branch.id == branch_id).update({"is_active": flag})
            db.commit()
        finally:
            db.close()

    def test_ship_rejects_inactive_branches(self):
        med = self._stock()
        self._set_active(self.dst, False)
        try:
            r = self._ship(med)
            self.assertEqual((r.status_code, r.json()["code"]), (400, "transfer_branch_inactive"), r.text)
        finally:
            self._set_active(self.dst, True)
        self._set_active(self.src, False)
        try:
            r = self._ship(med)
            self.assertEqual((r.status_code, r.json()["code"]), (400, "transfer_branch_inactive"), r.text)
        finally:
            self._set_active(self.src, True)

    def test_ship_rejects_non_positive_quantity(self):
        med = self._stock()
        for bad in (0, -3):
            r = self._ship(med, qty=bad)
            self.assertEqual(r.status_code, 422, (bad, r.text))

    def test_ship_unknown_medicine_is_404_not_stock_error(self):
        r = self._ship(999999)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "medicine_not_found"), r.text)

    def test_source_staff_cannot_receive_and_destination_staff_cannot_cancel(self):
        med = self._stock()
        tid = self._ship(med).json()["id"]
        # the sender's side must not confirm receipt: only the destination (or the owner) does
        r = self.c.post(f"/api/transfers/{tid}/receive", headers=self.h["pharmacist"])
        self.assertEqual((r.status_code, r.json()["code"]), (403, "branch_forbidden"), r.text)
        # the destination's side must not cancel: the sender takes the goods back
        r = self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h["inventory"])
        self.assertEqual((r.status_code, r.json()["code"]), (403, "branch_forbidden"), r.text)
        # the destination confirms fine
        r = self.c.post(f"/api/transfers/{tid}/receive", headers=self.h["inventory"])
        self.assertEqual((r.status_code, r.json()["status"]), (200, "completed"), r.text)

    def test_uninvolved_branch_sees_nothing_and_cannot_act(self):
        med = self._stock()
        tid = self._ship(med).json()["id"]
        listed = self.c.get("/api/transfers/in-transit", headers=self.h["ph_third"]).json()
        self.assertFalse(any(t["id"] == tid for t in listed), "a third branch must not see the transfer")
        self.assertEqual(self.c.post(f"/api/transfers/{tid}/receive", headers=self.h["ph_third"]).status_code, 403)
        self.assertEqual(self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h["ph_third"]).status_code, 403)
        # the two involved branches do see it
        for who in ("pharmacist", "inventory"):
            listed = self.c.get("/api/transfers/in-transit", headers=self.h[who]).json()
            self.assertTrue(any(t["id"] == tid for t in listed), who)
        self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h["admin"])

    def test_closed_transfer_stays_closed(self):
        med = self._stock()
        tid = self._ship(med).json()["id"]
        self.assertEqual(self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h["admin"]).status_code, 200)
        for what in ("receive", "cancel"):
            r = self.c.post(f"/api/transfers/{tid}/{what}", headers=self.h["admin"])
            self.assertEqual((r.status_code, r.json()["code"]), (400, "transfer_not_in_transit"), (what, r.text))


if __name__ == "__main__":
    unittest.main()
