"""A branch with no ETA identity of its own refuses; it never borrows another branch's (#2025).

`_setting` read `{key}_{branch_id}` and then fell back to the shared key for every branch, so branch 2 printed and
reported branch 1's code, address and POS serial. The shared keys are the primary branch's identity (the branch
that existed when they were entered, overridable with `eta_primary_branch_id`); any other branch must state its
own, and the receipt refuses instead of substituting someone else's identity.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_2025_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.finance import einvoice_config  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import get_settings_dict  # noqa: E402

SHARED = {
    "eta_rin": "774552901",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "BR-1",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main",
    "eta_branch_building": "1",
}


class EtaBranchIdentityRefusal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            first = db.query(Branch).order_by(Branch.id).first()
            cls.branch1_id = first.id
            second = Branch(name_en="Second", name_ar="الفرع التاني", code="BR2", address="")
            db.add(second)
            db.commit()
            cls.branch2_id = second.id
        finally:
            db.close()

    @property
    def branch1(self):
        return SimpleNamespace(id=self.branch1_id, address="")

    @property
    def branch2(self):
        return SimpleNamespace(id=self.branch2_id, address="")

    def test_a_second_branch_without_its_own_identity_refuses(self):
        cfg = einvoice_config.load_config(dict(SHARED), self.branch2)
        self.assertEqual(cfg.branch_code, "")
        self.assertEqual(cfg.pos_serial, "")
        self.assertEqual(cfg.governorate, "")
        self.assertIn("eta_branch_code", cfg.missing_for_building())

    def test_the_shared_keys_still_serve_the_primary_branch(self):
        cfg = einvoice_config.load_config(dict(SHARED), self.branch1)
        self.assertEqual(cfg.branch_code, "BR-1")
        self.assertEqual(cfg.pos_serial, "POS-1")

    def test_a_single_branch_pharmacy_needs_no_extra_settings(self):
        # one branch, the shared keys: the identity resolves exactly as before this change
        cfg = einvoice_config.load_config(dict(SHARED), self.branch1)
        self.assertEqual(cfg.missing_for_building(), [])

    def test_a_second_branch_with_its_own_keys_uses_them(self):
        settings = dict(SHARED)
        suffix = self.branch2_id
        settings.update(
            {
                f"eta_branch_code_{suffix}": "BR-2",
                f"eta_pos_serial_{suffix}": "POS-2",
                f"eta_branch_governorate_{suffix}": "Cairo",
                f"eta_branch_region_city_{suffix}": "Nasr City",
                f"eta_branch_street_{suffix}": "Abbas",
                f"eta_branch_building_{suffix}": "12",
            }
        )
        cfg = einvoice_config.load_config(settings, self.branch2)
        self.assertEqual(cfg.branch_code, "BR-2")
        self.assertEqual(cfg.pos_serial, "POS-2")

    def test_naming_another_primary_moves_the_shared_identity(self):
        settings = dict(SHARED)
        settings["eta_primary_branch_id"] = str(self.branch2.id)
        self.assertEqual(einvoice_config.load_config(settings, self.branch2).branch_code, "BR-1")
        self.assertEqual(einvoice_config.load_config(settings, self.branch1).branch_code, "")

    def test_branch_identity_is_what_the_sale_stores(self):
        self.assertEqual(
            einvoice_config.branch_identity(dict(SHARED), self.branch1), ("BR-1", "774552901", "POS-1")
        )
        # the branch keeps the company's tax number (it is the same taxpayer) but has no code or serial of its own
        self.assertEqual(einvoice_config.branch_identity(dict(SHARED), self.branch2), ("", "774552901", ""))


if __name__ == "__main__":
    unittest.main()
