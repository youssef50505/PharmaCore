"""The per-person cash-out limit applies to everyone but the owner.

`shift_cash_out` exempted any holder of `see_expected_cash` from the approval limit: the grant that lets a shift
manager see the expected cash before counting also meant they could take any amount of cash out of the drawer without
the owner ever being asked. The exemption is `is_owner` now; a grant holder over the limit gets the same pending
request an assistant gets. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_colimit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'colimit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, CashOutRequest, Expense, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "granted": ("grantedmgr", "granted123")}


class CashOutLimitIsTheOwnersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            branch_id = db.query(Branch).first().id
            db.add(User(username="grantedmgr", full_name_en="Granted Manager", full_name_ar="مدير بصلاحية",
                        password_hash=hash_password("granted123"), role="pharmacist", branch_id=branch_id,
                        is_active=True, perm_allow='["see_expected_cash"]'))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"cash_out_approval_threshold": "200"}}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete()
            db.query(Expense).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def _shift(self, role):
        r = self.c.post("/api/shifts/open", headers=self.h[role], json={"opening_cash": 5000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _cash_out(self, role, shift_id, amount, description):
        return self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h[role],
                           json={"category": "maintenance", "description": description, "amount": amount,
                                 "reference_no": f"R-{description}"})

    def test_the_grant_is_real(self):
        me = self.c.get("/api/auth/me", headers=self.h["granted"])
        self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_a_granted_manager_hits_the_limit_like_anyone_else(self):
        shift_id = self._shift("granted")
        first = self._cash_out("granted", shift_id, 150, "first payout")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertNotIn("pending", first.json(), first.json())
        second = self._cash_out("granted", shift_id, 100, "second payout")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json().get("pending"), f"above the limit the payout waits for the owner: {second.json()}")

    def test_the_owner_is_never_limited(self):
        shift_id = self._shift("admin")
        for amount, description in ((150, "owner first"), (150, "owner second")):
            r = self._cash_out("admin", shift_id, amount, description)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("pending", r.json(), r.json())


if __name__ == "__main__":
    unittest.main()
