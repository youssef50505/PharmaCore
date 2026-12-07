"""A branch has its own ETA identity, and an invoice keeps the identity it was issued under (#1727).

The branch code and device serial came from one global setting with per-branch overrides, and nothing required a
branch to have its own: two branches with no override submitted as the same device, which ETA reads as one POS. The
identity now lives on the branch, a second branch cannot claim a serial another branch holds, and the sale records the
code and device it was issued under so an old receipt can always be rebuilt.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_identity_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class EtaBranchIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        cls.branches = cls.c.get("/api/branches", headers=cls.h).json()
        if isinstance(cls.branches, dict):
            cls.branches = cls.branches.get("items", [])
        cls.first, cls.second = cls.branches[0]["id"], cls.branches[1]["id"]
        # a till needs an open drawer: the sale tests below are about the ETA snapshot, not about shifts
        for bid in (cls.first, cls.second):
            cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": bid, "opening_cash": 0})

    def _set(self, branch_id, **fields):
        return self.c.patch(f"/api/branches/{branch_id}", headers=self.h, json=fields)

    def test_a_branch_can_carry_its_own_code_and_device(self):
        r = self._set(self.first, eta_branch_code="0", eta_pos_serial="POS-A-0001")
        self.assertEqual(r.status_code, 200, r.text)
        row = next(b for b in self.c.get("/api/branches", headers=self.h).json() if b["id"] == self.first)
        self.assertEqual(row["eta_pos_serial"], "POS-A-0001")
        self.assertEqual(row["eta_branch_code"], "0")

    def test_a_second_branch_cannot_take_a_serial_another_branch_holds(self):
        self._set(self.first, eta_pos_serial="POS-SHARED-1")
        r = self._set(self.second, eta_pos_serial="POS-SHARED-1")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("eta_serial_taken", r.text)

    def test_the_holder_releases_the_serial_explicitly_and_then_the_other_branch_takes_it(self):
        self._set(self.first, eta_pos_serial="POS-MOVE-1")
        r = self.c.post(f"/api/branches/{self.first}/eta-identity/release", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["released"], "POS-MOVE-1")
        taken = self._set(self.second, eta_pos_serial="POS-MOVE-1")
        self.assertEqual(taken.status_code, 200, taken.text)

    def test_the_branch_column_wins_over_the_global_setting(self):
        self._set(self.first, eta_branch_code="7", eta_pos_serial="POS-BRANCH-7")
        settings = {"eta_branch_code": "1", "eta_pos_serial": "POS-GLOBAL"}
        br = self.c.get(f"/api/branches/{self.first}", headers=self.h)
        self.assertIn(br.status_code, (200, 405), br.text)
        db = SessionLocal()
        try:
            from app.models import Branch
            branch = db.get(Branch, self.first)
            cfg = load_config(settings, branch)
            self.assertEqual(cfg.branch_code, "7")
            self.assertEqual(cfg.pos_serial, "POS-BRANCH-7")
        finally:
            db.close()

    def _sell_one(self, branch_id):
        listed = self.c.get("/api/medicines?limit=1", headers=self.h).json()
        meds = listed["items"] if isinstance(listed, dict) else listed
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": branch_id, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": meds[0]["id"], "quantity": 1}]})

    def test_a_sale_without_a_branch_identity_still_completes_and_is_marked_not_submitted(self):
        self._set(self.first, eta_branch_code="", eta_pos_serial="")
        sale = self._sell_one(self.first)
        self.assertIn(sale.status_code, (200, 201), sale.text)
        db = SessionLocal()
        try:
            row = db.get(Sale, sale.json()["id"])
            self.assertEqual(row.eta_branch_code, "")
            self.assertEqual(row.eta_pos_serial, "")
            self.assertEqual(row.eta_status, "not_submitted", "the sale stands; only its e-invoice is held back")
        finally:
            db.close()

    def test_a_sale_records_the_identity_it_was_issued_under(self):
        self._set(self.first, eta_branch_code="7", eta_pos_serial="POS-SNAP-7")
        sale = self._sell_one(self.first)
        self.assertIn(sale.status_code, (200, 201), sale.text)
        db = SessionLocal()
        try:
            row = db.get(Sale, sale.json()["id"])
            self.assertEqual(row.eta_branch_code, "7")
            self.assertEqual(row.eta_pos_serial, "POS-SNAP-7")
            self.assertEqual(row.eta_status, "pending_config")
            # the identity changes afterwards: the invoice keeps the one it was issued under
            self._set(self.first, eta_branch_code="9", eta_pos_serial="POS-OTHER-9")
            db.expire_all()
            self.assertEqual(db.get(Sale, row.id).eta_pos_serial, "POS-SNAP-7")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
