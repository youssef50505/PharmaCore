"""Who reads the daily closing: the owner, or a shift manager holding the expected-cash grant.

`_owner` in `api/daily_closing.py` refused with `report_owner_only` and the detail "This report is for the owner
only" (the module docstring said the same), but the guard was `can_see_expected_cash` alone - a per-user grant the
owner can hand to anybody, including an assistant. The grant is what lets a shift manager reconcile the day, so the
manager keeps it; an assistant holding it does not get the branch's drawer variances. Isolated temporary SQLite
database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dcaccess_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dcaccess.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "manager": ("grantmgr", "grant123"),
          "assistant": ("grantassist", "grant123")}
TODAY = clock.today().isoformat()


class DailyClosingAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branch_id = db.query(Branch).first().id
            for username, role, name in (("grantmgr", "pharmacist", "Granted Manager"),
                                         ("grantassist", "assistant", "Granted Assistant")):
                db.add(User(username=username, full_name_en=name, full_name_ar=name, password_hash=hash_password("grant123"),
                            role=role, branch_id=branch_id, is_active=True, perm_allow='["see_expected_cash"]'))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, path):
        return self.c.get(path, headers=self.h[role], params={"day": TODAY})

    def test_the_grant_is_real_on_both_accounts(self):
        for role in ("manager", "assistant"):
            me = self.c.get("/api/auth/me", headers=self.h[role])
            self.assertEqual(me.status_code, 200, me.text)
            self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_the_owner_reads_the_day(self):
        r = self.call("admin", "/api/finance/daily-closing")
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_shift_manager_with_the_grant_reads_the_day(self):
        r = self.call("manager", "/api/finance/daily-closing")
        self.assertEqual(r.status_code, 200, r.text)

    def test_an_assistant_with_the_grant_is_refused_the_day(self):
        for path in ("/api/finance/daily-closing", "/api/finance/daily-closing/export"):
            r = self.call("assistant", path)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json().get("code"), "report_owner_only", r.json())

    def test_the_refusal_names_who_may_read_it(self):
        r = self.call("assistant", "/api/finance/daily-closing")
        detail = r.json()["detail"]
        for who in ("owner", "shift manager"):
            self.assertIn(who, detail, f"the message has to name the {who}: {detail}")
        ar = translate_detail(detail)
        self.assertNotEqual(ar, detail, "the refusal has an Arabic detail")
        for who in ("مالك", "مدير الشفت"):  # "المالك" carries the preposition as "للمالك"
            self.assertIn(who, ar, f"the Arabic names {who}: {ar}")


if __name__ == "__main__":
    unittest.main()
