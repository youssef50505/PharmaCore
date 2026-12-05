"""Stock ledger access: who may read it and which branches they see. Roles outside admin/pharmacist get 403, a
request without a token gets 401, a branch-bound pharmacist only ever sees his own branch (a foreign branch_id is
403, no branch_id is narrowed to his own), and a pharmacist account with no branch is blocked. Isolated temporary
SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_slaccess_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'slaccess.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

URL = "/api/inventory/stock-ledger"
LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),  # Nasr City branch
    "inventory": ("inventory", "inv123"),  # Maadi branch (pharmacist role)
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}


class StockLedgerAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_a = db.query(User.branch_id).filter(User.username == "pharmacist").scalar()
            cls.branch_b = db.query(User.branch_id).filter(User.username == "inventory").scalar()
            when = datetime.combine(clock.today().replace(day=1), datetime.min.time()) + timedelta(hours=9)
            cls.med = {}
            for tag, branch, qty in (("SLACCA", cls.branch_a, 7), ("SLACCB", cls.branch_b, 11)):
                m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                             purchase_price=2, selling_price=5, min_stock=1)
                db.add(m)
                db.flush()
                b = MedicineBatch(medicine_id=m.id, branch_id=branch, batch_number=tag, expiry_date=clock.today() + timedelta(days=300),
                                  quantity=qty, initial_quantity=qty, purchase_price=2, selling_price=5, status="active")
                db.add(b)
                db.flush()
                db.add(StockMovement(units_per_box=1, medicine_id=m.id, batch_id=b.id, branch_id=branch, movement_type="purchase", quantity_change=qty, created_at=when))
                cls.med[tag] = m.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            cls.h[role] = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': u, 'password': p}).json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, qs=""):
        return self.c.get(f"{URL}?{qs}", headers=self.h[role])

    def names(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return {x["medicine_name_en"] for x in r.json()["rows"] if x["medicine_name_en"].startswith("SLACC")}

    def test_no_token_is_401(self):
        self.assertEqual(self.c.get(URL).status_code, 401)
        self.assertEqual(self.c.get(URL, headers={"Authorization": "Bearer not-a-token"}).status_code, 401)

    def test_assistant_and_delivery_roles_are_forbidden(self):
        for role in ("cashier", "delivery"):
            r = self.get(role)
            self.assertEqual(r.status_code, 403, role)
            self.assertNotIn("rows", r.json(), role)

    def test_pharmacist_without_branch_id_sees_only_his_branch(self):
        r = self.get("pharmacist", "q=SLACC")
        self.assertEqual(self.names(r), {"SLACCA"})
        self.assertEqual(r.json()["branch_id"], self.branch_a)
        self.assertEqual(r.json()["totals"]["received"], 7)
        self.assertEqual(self.names(self.get("inventory", "q=SLACC")), {"SLACCB"})

    def test_pharmacist_cannot_read_another_branch(self):
        r = self.get("pharmacist", f"branch_id={self.branch_b}&q=SLACC")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "branch_forbidden")
        self.assertEqual(self.get("pharmacist", f"branch_id={self.branch_b}&medicine_id={self.med['SLACCB']}").status_code, 403)

    def test_pharmacist_asking_for_a_foreign_medicine_gets_nothing(self):
        r = self.get("pharmacist", f"medicine_id={self.med['SLACCB']}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["rows"], r.json()["total"]), ([], 0))

    def test_own_branch_id_is_allowed(self):
        self.assertEqual(self.names(self.get("pharmacist", f"branch_id={self.branch_a}&q=SLACC")), {"SLACCA"})

    def test_owner_sees_every_branch_or_filters_to_one(self):
        self.assertEqual(self.names(self.get("admin", "q=SLACC")), {"SLACCA", "SLACCB"})
        self.assertEqual(self.names(self.get("admin", f"branch_id={self.branch_b}&q=SLACC")), {"SLACCB"})

    def test_pharmacist_account_without_a_branch_is_blocked(self):
        db = SessionLocal()
        try:
            db.query(User).filter(User.username == "pharmacist").update({"branch_id": None})
            db.commit()
        finally:
            db.close()
        try:
            r = self.get("pharmacist")
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json()["code"], "branch_unlinked")
        finally:
            db = SessionLocal()
            try:
                db.query(User).filter(User.username == "pharmacist").update({"branch_id": self.branch_a})
                db.commit()
            finally:
                db.close()

    def test_deactivated_pharmacist_token_is_rejected(self):
        db = SessionLocal()
        try:
            db.query(User).filter(User.username == "pharmacist").update({"is_active": False})
            db.commit()
        finally:
            db.close()
        try:
            self.assertIn(self.get("pharmacist").status_code, (401, 403))
        finally:
            db = SessionLocal()
            try:
                db.query(User).filter(User.username == "pharmacist").update({"is_active": True})
                db.commit()
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
