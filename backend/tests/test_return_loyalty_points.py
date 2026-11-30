"""Returns take back the points earned and give back the points redeemed, in proportion, with no rounding drift."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retloy_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retloy.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnLoyaltyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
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

    def points(self, cid):
        db = SessionLocal()
        try:
            return db.get(Customer, cid).loyalty_points
        finally:
            db.close()

    def customer(self, pts):
        r = self.c.post("/api/customers", headers=self.h, json={"name_en": f"L{pts}", "phone": f"0140000{pts:04d}", "address": "12 Nile Street"})
        cid = r.json()["id"]
        db = SessionLocal()
        try:
            db.get(Customer, cid).loyalty_points = pts
            db.commit()
        finally:
            db.close()
        return cid

    def test_returning_everything_in_pieces_restores_the_starting_points_exactly(self):
        cid = self.customer(40)
        s = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": cid, "payment_method": "cash", "amount_paid": 100000,
                                                            "redeem_loyalty_points": 7, "items": [{"medicine_id": self.med_id, "quantity": 3}]}).json()
        earned, redeemed = s["loyalty_points_earned"], 7
        self.assertEqual(self.points(cid), 40 - redeemed + earned)
        rows = self.c.get("/api/sales", headers=self.h).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        item = next(x for x in rows if x["id"] == s["id"])["items"][0]
        for _ in range(3):
            r = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.points(cid), 40)  # the sale never happened

    def test_a_partial_return_gives_back_part_of_the_redeemed_points(self):
        cid = self.customer(30)
        s = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": cid, "payment_method": "cash", "amount_paid": 100000,
                                                            "redeem_loyalty_points": 10, "items": [{"medicine_id": self.med_id, "quantity": 2}]}).json()
        after_sale = self.points(cid)
        rows = self.c.get("/api/sales", headers=self.h).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        item = next(x for x in rows if x["id"] == s["id"])["items"][0]
        self.c.post(f"/api/sales/{s['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        expected = after_sale - round(s["loyalty_points_earned"] / 2 + 1e-9) + 5
        self.assertEqual(self.points(cid), expected)


if __name__ == "__main__":
    unittest.main()
