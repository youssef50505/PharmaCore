"""A refund above the approval limit leaves the drawer only with the owner.

`create_return_invoice` refused with `return_owner_approval_required` and "Returns above X EGP must be completed by
the owner." but the guard was `can_see_expected_cash` - the grantable capability the owner hands a shift manager. A
grant holder could therefore refund any amount out of the drawer. The guard is `is_owner` now, and since the approval
request exists (#1256) an over-limit return by a non-owner is recorded as a pending request instead of executing:
nothing leaves the drawer until the owner approves. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rett_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rett.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SaleReturn, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "granted": ("grantedmgr", "granted123")}


class ReturnThresholdIsTheOwnersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branch_id = db.query(Branch).first().id
            db.add(User(username="grantedmgr", full_name_en="Granted Manager", full_name_ar="مدير بصلاحية",
                        password_hash=hash_password("granted123"), role="pharmacist", branch_id=branch_id,
                        is_active=True, perm_allow='["see_expected_cash"]'))
            # an invoice-less return is priced off the sale lines it consumes (#2089), so the demo sales go and
            # each test makes its own sale at the shelf price it read - the amount it asks for is then its own
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            med = db.query(Medicine).filter(Medicine.is_active.is_(True), Medicine.selling_price > 0).first()
            cls.med_id = med.id
            cls.price = float(med.selling_price)
            cls.branch_id = branch_id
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
        # the seed leaves the demo drawers as it left them; a refused or accepted return needs an open one
        opened = cls.c.post("/api/shifts/open", headers=cls.h["granted"], json={"opening_cash": 1000})
        assert opened.status_code in (200, 400), opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self, quantity):
        sold = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": self.branch_id, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": "box"}],
        })
        self.assertEqual(200, sold.status_code, sold.text)

    def _return(self, role, quantity):
        return self.c.post("/api/returns", headers=self.h[role], json={
            "branch_id": self.branch_id, "refund_method": "cash", "reason": "customer changed their mind",
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": "box",
                       "batch_number": f"RET-{role}-{quantity}",
                       # the lot is incidental setup for these tests (they test something else, not the batch
                       # rule): opening a lot by name is deliberate here, never the default (#2448)
                       "create_missing_batch": True,
                       "expiry_date": (date.today() + timedelta(days=365)).isoformat()}],
        })

    def test_the_grant_is_real(self):
        me = self.c.get("/api/auth/me", headers=self.h["granted"])
        self.assertEqual(me.status_code, 200, me.text)
        self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_a_granted_manager_cannot_refund_above_the_limit(self):
        # since the approval request exists, "cannot" means the return waits for the owner instead of executing
        quantity = max(2, int(200 / max(self.price, 1)) + 1)
        self._sell(quantity)
        r = self._return("granted", quantity)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), r.json())
        db = SessionLocal()
        try:
            self.assertEqual(db.query(SaleReturn).count(), 0, "nothing leaves the drawer before the owner decides")
        finally:
            db.close()

    def test_a_granted_manager_still_refunds_below_the_limit(self):
        self._sell(1)
        r = self._return("granted", 1)
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_owner_refunds_above_the_limit(self):
        quantity = max(2, int(200 / max(self.price, 1)) + 1)
        self._sell(quantity)
        r = self._return("admin", quantity)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
