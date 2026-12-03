"""An account with the older "owner" role is the owner everywhere else in the API (is_owner, pages_for),
but effective_roles("owner") was {"owner"}, so every endpoint guarded by require_roles(["admin"]) answered
it 403: the settings write and the security role matrix among them. Found in the file-by-file pass (D25).

The fix is one alias, owner -> admin, next to the retired-role aliases.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_owneralias_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'oa.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from starlette.requests import Request  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.core.permissions import has_role, is_owner, permissions_for  # noqa: E402
from app.core.security import hash_password, require_roles  # noqa: E402
from app.models import Branch, User  # noqa: E402


def _request() -> Request:
    return Request({"type": "http", "method": "PUT", "path": "/api/settings",
                    "headers": [], "query_string": b"", "client": ("test", 1)})


class OwnerAliasAdminGuardTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        b = Branch(name_en="Main", name_ar="الرئيسي", code="M1")
        self.db.add(b)
        self.db.flush()
        self.owner = User(username="boss", password_hash=hash_password("boss12345678"), full_name_en="Boss",
                          full_name_ar="المالك", role="owner", branch_id=b.id)
        self.admin = User(username="admin", password_hash=hash_password("admin12345678"), full_name_en="Admin",
                          full_name_ar="المدير", role="admin", branch_id=b.id)
        self.db.add_all([self.owner, self.admin])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        engine.dispose()

    def test_the_owner_alias_is_the_owner(self):
        self.assertTrue(is_owner(self.owner))
        self.assertTrue(is_owner(self.admin))
        self.assertIn("settings", permissions_for(self.owner)["pages"])
        self.assertTrue(permissions_for(self.owner)["finance"])
        self.assertTrue(permissions_for(self.owner)["manage_staff"])

    def test_the_owner_alias_passes_an_admin_only_guard(self):
        checker = require_roles(["admin"])
        self.assertIs(checker(request=_request(), current_user=self.owner), self.owner)
        self.assertIs(checker(request=_request(), current_user=self.admin), self.admin)

    def test_the_alias_does_not_widen_any_other_role(self):
        for role in ("pharmacist", "assistant", "delivery"):
            self.assertFalse(has_role(role, "admin"), role)
        self.assertFalse(has_role("owner", "pharmacist"))
        with self.assertRaises(ApiError) as ctx:
            require_roles(["admin"])(request=_request(),
                                     current_user=User(username="p", role="pharmacist", password_hash="x"))
        self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
