"""The remaining backend comparisons that named the owner role literally, instead of asking is_owner().

The owner account has two names (OWNER_ROLES: admin and owner). is_owner() has always accepted both, and the page
mapping maps both onto the admin page set, but a few checks compared the role string: the branch resolver of the
shift read model (an owner-role account with a branch of its own could not open another branch's shift figures) and
the staff count of the first-day checklist (an owner-role account was counted as staff). Found in the file-by-file
pass, same class as D25/D27. The discount cap in sales_service now asks has_role(), so a retired role the startup
merge kept (inventory_manager) is capped like the pharmacist it was merged into.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_owneraliasbe_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'oab.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.permissions import has_role, is_owner  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.pos.shift_read_model import resolve_branch  # noqa: E402


class OwnerAliasBackendGuardTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        self.b1 = Branch(name_en="Main", name_ar="الرئيسي", code="M1")
        self.b2 = Branch(name_en="Second", name_ar="الثاني", code="M2")
        self.db.add_all([self.b1, self.b2])
        self.db.flush()
        self.owner = User(username="boss", password_hash=hash_password("boss12345678"), full_name_en="Boss",
                          full_name_ar="المالك", role="owner", branch_id=self.b1.id)
        self.pharm = User(username="pharm", password_hash=hash_password("pharm12345678"), full_name_en="Pharm",
                          full_name_ar="صيدلي", role="pharmacist", branch_id=self.b1.id)
        self.db.add_all([self.owner, self.pharm])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        engine.dispose()

    def test_the_owner_alias_resolves_any_branch(self):
        self.assertTrue(is_owner(self.owner))
        self.assertEqual(resolve_branch(self.owner, self.b2.id, self.db), self.b2.id)
        # an owner without a branch choice keeps his own branch, not the main one
        self.assertEqual(resolve_branch(self.owner, None, self.db), self.b1.id)

    def test_staff_are_still_pinned_to_their_branch(self):
        self.assertEqual(resolve_branch(self.pharm, self.b2.id, self.db), self.b1.id)

    def test_the_discount_cap_covers_every_name_the_pharmacist_role_answers_to(self):
        # ROLE_ALIASES runs one way (pharmacist behaves like shift_manager), so a retired row does NOT inherit the new
        # role: the cap has to name all three, or a shift_manager row loses the 20% limit it used to have
        for role in ("pharmacist", "shift_manager", "inventory_manager"):
            self.assertTrue(has_role(role, "pharmacist", "shift_manager", "inventory_manager"), role)
        for role in ("assistant", "cashier", "delivery", "owner", "admin"):
            self.assertFalse(has_role(role, "pharmacist", "shift_manager", "inventory_manager"), role)


if __name__ == "__main__":
    unittest.main()
