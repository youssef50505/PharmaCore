"""Deleting a branch with its data: admin only, typed confirmation, main branch protected, audit chain intact."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchdel_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'branchdel.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.audit_integrity import verify_audit_chain  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale, Shift, StockMovement, StockTransfer, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BranchDeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def make_branch_with_data(self, code):
        r = self.call("admin", "POST", "/api/branches", {"name_en": "Temp " + code, "name_ar": "فرع " + code, "code": code})
        self.assertEqual(r.status_code, 200, r.text)
        bid = r.json()["id"]
        with SessionLocal() as db:
            main = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            batch = (db.query(MedicineBatch).filter(MedicineBatch.branch_id == main.id, MedicineBatch.status == "active",
                                                    MedicineBatch.quantity > 20, MedicineBatch.expiry_date > clock.today()).first())
            med_id, main_id = batch.medicine_id, main.id
        r = self.call("admin", "POST", "/api/branches/transfers",
                      {"from_branch_id": main_id, "to_branch_id": bid, "medicine_id": med_id, "quantity": 5})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:  # a sale needs an open shift in its branch
            admin_id = db.query(User).filter(User.username == "admin").first().id
            db.add(Shift(branch_id=bid, opened_by=admin_id, opening_cash=0, status="open"))
            db.commit()
        # a sale in the new branch, so sales, items and payments are removed with it
        r = self.call("admin", "POST", "/api/sales", {"branch_id": bid, "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                                                      "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        return bid, main_id

    def counts(self, bid):
        with SessionLocal() as db:
            return {
                "batches": db.query(MedicineBatch).filter(MedicineBatch.branch_id == bid).count(),
                "movements": db.query(StockMovement).filter(StockMovement.branch_id == bid).count(),
                "transfers": db.query(StockTransfer).filter((StockTransfer.to_branch_id == bid) | (StockTransfer.from_branch_id == bid)).count(),
                "sales": db.query(Sale).filter(Sale.branch_id == bid).count(),
            }

    def test_delete_branch_with_data(self):
        bid, main_id = self.make_branch_with_data("DEL-1")
        before = self.counts(bid)
        self.assertGreater(before["batches"], 0)
        self.assertGreater(before["transfers"], 0)
        self.assertGreater(before["sales"], 0)
        with SessionLocal() as db:
            meds = db.query(Medicine).count()
            main_units = sum(b.quantity for b in db.query(MedicineBatch).filter(MedicineBatch.branch_id == main_id))

        # typed name must match, only admin may delete
        self.assertEqual(self.call("admin", "DELETE", f"/api/branches/{bid}?confirm=wrong").status_code, 400)
        self.assertEqual(self.call("cashier", "DELETE", f"/api/branches/{bid}?confirm=Temp%20DEL-1").status_code, 403)
        self.assertEqual(self.counts(bid), before)

        with SessionLocal() as db:
            chain_before = verify_audit_chain(db)
        r = self.call("admin", "DELETE", f"/api/branches/{bid}?confirm=Temp%20DEL-1")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        self.assertEqual(self.counts(bid), {"batches": 0, "movements": 0, "transfers": 0, "sales": 0})

        ids = [b["id"] for b in self.call("admin", "GET", "/api/branches").json()]
        self.assertNotIn(bid, ids)
        self.assertEqual(self.call("admin", "DELETE", f"/api/branches/{bid}?confirm=x").status_code, 404)
        with SessionLocal() as db:
            self.assertEqual(db.query(Medicine).count(), meds)  # medicines untouched
            self.assertEqual(db.query(Branch).filter(Branch.id == bid).first().is_active, False)
            # stock that was transferred out of the main branch is not given back, the rest of it is untouched
            self.assertEqual(sum(b.quantity for b in db.query(MedicineBatch).filter(MedicineBatch.branch_id == main_id)), main_units)
            after = verify_audit_chain(db)
            self.assertEqual((after["ok"], after["first_bad_id"], after["reason"]), (chain_before["ok"], chain_before["first_bad_id"], chain_before["reason"]))  # deleting must not damage the audit chain
        # the audit row of the delete is there
        with SessionLocal() as db:
            from app.models import AuditLog
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "BRANCH_DELETED").count(), 1)
        # the code can be used again
        r = self.call("admin", "POST", "/api/branches", {"name_en": "Again", "name_ar": "تاني", "code": "DEL-1"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_main_branch_and_staff_are_protected(self):
        with SessionLocal() as db:
            main = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            name, mid = main.name_en, main.id
        r = self.call("admin", "DELETE", f"/api/branches/{mid}?confirm={name}")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json().get("code") or r.json().get("detail", {}).get("code"), "branch_main_cannot_delete", r.text)

        r = self.call("admin", "POST", "/api/branches", {"name_en": "Staffed", "name_ar": "فرع موظفين", "code": "STAFF-1"})
        bid = r.json()["id"]
        with SessionLocal() as db:
            u = db.query(User).filter(User.username == "cashier").first()
            old = u.branch_id
            u.branch_id = bid
            db.commit()
        r = self.call("admin", "DELETE", f"/api/branches/{bid}?confirm=Staffed")
        self.assertEqual(r.status_code, 400, r.text)
        with SessionLocal() as db:
            db.query(User).filter(User.username == "cashier").first().branch_id = old
            db.commit()
        self.assertEqual(self.call("admin", "DELETE", f"/api/branches/{bid}?confirm=Staffed").status_code, 200)


if __name__ == "__main__":
    unittest.main()
