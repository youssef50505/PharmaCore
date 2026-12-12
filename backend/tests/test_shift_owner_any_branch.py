"""The owner may open a drawer in any branch, and nobody else may open one outside their own.

`GET /api/shifts/current?branch_id=2` said `can_open: true` while `POST /api/shifts/open` refused the owner with
400 `staff_wrong_branch` for the same question, so the only way to sell in a second branch was to have a branch-2
user open the drawer first (#1725). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ownerbranch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ownerbranch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OwnerOpensDrawerAnyBranchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="OWNBR-A", name_ar="OWNBR-A", barcode="OWNBR-A", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.uid = {}, {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[name] = cls.c.get("/api/auth/me", headers=cls.h[name]).json()["id"]
        # a second branch, with a drawer and stock in it
        r = cls.c.post("/api/branches", headers=cls.h["admin"],
                       json={"name_en": "Second", "name_ar": "الثاني", "code": "OWNBR-2", "address": "",
                             "phone": "", "manager_name": "", "is_main": False})
        assert r.status_code == 200, r.text
        cls.branch2 = r.json()["id"]
        db = SessionLocal()
        try:
            db.add(MedicineBatch(medicine_id=cls.med_id, branch_id=cls.branch2, batch_number="OWNBR-B2", quantity=100,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h["admin"],
                            json={"counted_cash": 0, "difference_reason": "cleanup", "notes": "",
                                  "close_reason": "cleanup between cases"})
        finally:
            db.close()

    def _register(self, name, branch_id):
        r = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": branch_id, "name": name})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_the_owner_opens_a_drawer_in_a_branch_he_is_not_assigned_to(self):
        reg = self._register("Owner B2", self.branch2)
        current = self.c.get(f"/api/shifts/current?branch_id={self.branch2}", headers=self.h["admin"]).json()
        self.assertTrue(current["can_open"], "the screen already said he may open here")
        r = self.c.post("/api/shifts/open", headers=self.h["admin"],
                        json={"branch_id": self.branch2, "opening_cash": 0, "register_id": reg})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["branch_id"], self.branch2)
        # and the drawer is usable: a sale in that branch goes through
        sale = self.c.post("/api/sales", headers=self.h["admin"],
                           json={"branch_id": self.branch2, "payment_method": "cash", "amount_paid": 100000,
                                 "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)

    def test_a_cashier_still_opens_only_in_his_own_branch(self):
        reg = self._register("Cashier B2", self.branch2)
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.branch2, "opening_cash": 0, "register_id": reg})
        self.assertEqual(r.status_code, 403, r.text)  # the branch guard refuses before the drawer is reached

    def test_the_owner_cannot_add_staff_from_another_branch_to_the_drawer(self):
        reg = self._register("Owner B2 Staff", self.branch2)
        r = self.c.post("/api/shifts/open", headers=self.h["admin"],
                        json={"branch_id": self.branch2, "opening_cash": 0, "register_id": reg,
                              "member_ids": [self.uid["cashier"]]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "staff_wrong_branch")
