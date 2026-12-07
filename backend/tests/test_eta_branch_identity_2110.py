"""A second branch sends its own e-invoice identity, not the first branch's.

`einvoice_config._setting` reads `{key}_{branch_id}` before the shared value, so per-branch keys were the only way a
branch could state its identity. The settings whitelist was a hand-written list that knew the 13 shared ETA keys and
nothing else, so `eta_branch_code_2` came back 422 - branch 2 printed and reported branch 1's identity with no path to
fix it. The whitelist now generates the per-branch shape from einvoice_config.BRANCH_KEYS.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_branch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.finance import einvoice_config  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402


class EtaBranchIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch1_id = db.query(Branch).order_by(Branch.id).first().id
            second = Branch(name_en="Second", name_ar="الفرع التاني", code="BR2", address="")
            db.add(second)
            db.commit()
            cls.branch2_id = second.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    def test_a_branch_can_state_its_own_eta_identity(self):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {
            "eta_enabled": "true",
            "eta_branch_code": "1",
            "eta_branch_street": "شارع الفرع الأول",
            f"eta_branch_code_{self.branch2_id}": "2",
            f"eta_branch_street_{self.branch2_id}": "شارع الفرع التاني",
        }})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            settings = get_settings_dict(db)
            branch2 = db.query(Branch).filter(Branch.id == self.branch2_id).first()
            cfg2 = einvoice_config.load_config(settings, branch2)
            branch1 = db.query(Branch).filter(Branch.id == self.branch1_id).first()
            cfg1 = einvoice_config.load_config(settings, branch1)
        finally:
            db.close()
        self.assertEqual(cfg2.branch_code, "2")
        self.assertEqual(cfg2.street, "شارع الفرع التاني")
        self.assertEqual(cfg1.branch_code, "1")  # branch 1 is untouched by branch 2's override

    def test_a_non_eta_key_cannot_borrow_the_per_branch_shape(self):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"tax_rate_2": "14"}})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("unknown", r.text.lower())

    def test_a_branch_that_does_not_exist_is_refused(self):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"eta_branch_code_999": "9"}})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("999", r.text)


if __name__ == "__main__":
    unittest.main()
