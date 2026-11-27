"""Two people editing the same branch: a stale If-Match is refused with 412, a fresh one is accepted, no header keeps working."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchetag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BranchEtagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.main = db.query(Branch).filter(Branch.is_main == True).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def listing(self):
        return {b["id"]: b for b in self.c.get("/api/branches", headers=self.h).json()}

    def test_list_carries_a_stable_etag(self):
        a = self.listing()[self.main]["etag"]
        self.assertRegex(a, r'^"[0-9a-f]{16}"$')
        self.assertEqual(self.listing()[self.main]["etag"], a)

    def test_stale_write_is_refused_and_fresh_write_wins(self):
        tag0 = self.listing()[self.main]["etag"]
        r1 = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": tag0}, json={"phone": "0100000001"})
        self.assertEqual(r1.status_code, 200, r1.text)
        tag1 = r1.json()["etag"]
        self.assertNotEqual(tag0, tag1)
        # the second person still holds the old tag: refused, nothing overwritten
        r2 = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": tag0}, json={"phone": "0100000002"})
        self.assertEqual(r2.status_code, 412, r2.text)
        self.assertIn("اتعدّل", r2.json()["detail"])
        self.assertEqual(self.listing()[self.main]["phone"], "0100000001")
        r3 = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": tag1}, json={"phone": "0100000003"})
        self.assertEqual(r3.status_code, 200, r3.text)

    def test_no_header_keeps_old_behaviour_and_weak_tag_never_matches(self):
        r = self.c.patch(f"/api/branches/{self.main}", headers=self.h, json={"manager_name": "A"})
        self.assertEqual(r.status_code, 200, r.text)
        tag = self.listing()[self.main]["etag"]
        weak = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": "W/" + tag}, json={"manager_name": "B"})
        self.assertEqual(weak.status_code, 412)
        star = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": "*"}, json={"manager_name": "C"})
        self.assertEqual(star.status_code, 200)
        listed = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": '"nope", ' + self.listing()[self.main]["etag"]}, json={"manager_name": "D"})
        self.assertEqual(listed.status_code, 200)

    def test_two_simultaneous_saves_with_the_same_tag_only_one_wins(self):
        import threading
        tag = self.listing()[self.main]["etag"]
        codes = []

        def save(n):
            r = self.c.patch(f"/api/branches/{self.main}", headers={**self.h, "If-Match": tag}, json={"address": f"addr {n}"})
            codes.append(r.status_code)

        ts = [threading.Thread(target=save, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(codes), [200] + [412] * 5)

    def test_a_patch_that_changes_nothing_keeps_the_tag(self):
        cur = self.listing()[self.main]
        r = self.c.patch(f"/api/branches/{self.main}", headers=self.h, json={"phone": cur["phone"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["etag"], cur["etag"])


if __name__ == "__main__":
    unittest.main()
