"""Transfers endpoints honor the owner's per-employee page denies and the role gate. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_trperm_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tp.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransfersPermissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.inv_branch = db.query(User).filter(User.username == "inventory").first().branch_id
            cls.admin_branch = db.query(User).filter(User.username == "admin").first().branch_id
            cls.med = db.query(Medicine).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for key, (u, p) in {"admin": ("admin", "admin123"), "inventory": ("inventory", "inv123"),
                            "assistant": ("assistant", "assist123"), "delivery": ("delivery", "deliver123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.h[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _deny(self, username, key):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == username).first()
            u.perm_deny = f'["{key}"]'
            db.commit()
        finally:
            db.close()

    def _clear(self, username):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == username).first()
            u.perm_deny = None
            db.commit()
        finally:
            db.close()

    def test_in_transit_honors_page_deny(self):
        self._deny("inventory", "page:transfers")
        try:
            r = self.c.get("/api/transfers/in-transit", headers=self.h["inventory"])
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "page_forbidden")
        finally:
            self._clear("inventory")

    def test_cancel_honors_page_deny(self):
        r = self.c.post("/api/transfers/ship", headers=self.h["admin"],
                        json={"from_branch_id": self.inv_branch, "to_branch_id": self.admin_branch,
                              "medicine_id": self.med, "quantity": 1})
        self.assertEqual(r.status_code, 200, r.text)
        tid = r.json()["id"]
        self._deny("inventory", "page:transfers")
        try:
            r = self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h["inventory"])
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["code"], "page_forbidden")
        finally:
            self._clear("inventory")
        # after the deny is lifted the same staff action works again
        r = self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h["inventory"])
        self.assertEqual(r.status_code, 200, r.text)

    def test_legacy_list_and_create_gated(self):
        for who in ("assistant", "delivery"):
            self.assertEqual(self.c.get("/api/branches/transfers", headers=self.h[who]).status_code, 403)
            r = self.c.post("/api/branches/transfers", headers=self.h[who],
                            json={"from_branch_id": self.admin_branch, "to_branch_id": self.inv_branch,
                                  "medicine_id": self.med, "quantity": 1})
            self.assertEqual(r.status_code, 403)
        # admin (has the transfers page) still reads and creates
        self.assertEqual(self.c.get("/api/branches/transfers", headers=self.h["admin"]).status_code, 200)
        r = self.c.post("/api/branches/transfers", headers=self.h["admin"],
                        json={"from_branch_id": self.admin_branch, "to_branch_id": self.inv_branch,
                              "medicine_id": self.med, "quantity": 1})
        self.assertEqual(r.status_code, 200, r.text)

    def test_staff_without_deny_keeps_reading_in_transit(self):
        r = self.c.get("/api/transfers/in-transit", headers=self.h["inventory"])
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
