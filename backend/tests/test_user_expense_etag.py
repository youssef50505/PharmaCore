"""Users and expenses: a stale If-Match is refused with 412, a fresh one is accepted, no header keeps working; the tag does not leak the salary."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ueetag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class UserExpenseEtagTests(unittest.TestCase):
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

    def users(self):
        return {u["id"]: u for u in self.c.get("/api/users", headers=self.h).json()}

    def expenses(self):
        return {e["id"]: e for e in self.c.get("/api/finance/summary", headers=self.h).json()["expenses"]}

    def new_expense(self, desc="Cleaning"):
        r = self.c.post("/api/finance/expenses", headers=self.h, json={"branch_id": self.main, "category": "maintenance", "description": desc, "amount": 25, "payment_method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def other_user(self):
        return next(u for u in self.users().values() if u["role"] != "admin")

    # ---- users
    def test_user_stale_write_refused_fresh_accepted(self):
        u = self.other_user()
        self.assertRegex(u["etag"], r'^"[0-9a-f]{16}"$')
        r1 = self.c.put(f"/api/users/{u['id']}", headers={**self.h, "If-Match": u["etag"]}, json={"phone": "01099990001"})
        self.assertEqual(r1.status_code, 200, r1.text)
        r2 = self.c.put(f"/api/users/{u['id']}", headers={**self.h, "If-Match": u["etag"]}, json={"phone": "01099990002"})
        self.assertEqual(r2.status_code, 412, r2.text)
        self.assertEqual(self.users()[u["id"]]["phone"], "01099990001")
        r3 = self.c.put(f"/api/users/{u['id']}", headers={**self.h, "If-Match": r1.json()["etag"]}, json={"phone": "01099990003"})
        self.assertEqual(r3.status_code, 200, r3.text)

    def test_user_without_header_still_works(self):
        u = self.other_user()
        self.assertEqual(self.c.put(f"/api/users/{u['id']}", headers=self.h, json={"shift_schedule": "Night"}).status_code, 200)

    def test_user_etag_changes_with_salary_but_is_keyed(self):
        u = self.other_user()
        r = self.c.put(f"/api/users/{u['id']}", headers=self.h, json={"salary": 4321})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(r.json()["etag"], u["etag"])
        import hashlib, json
        for guess in (4321, 4321.0):
            raw = json.dumps([guess], separators=(",", ":"))
            self.assertNotIn(hashlib.sha256(raw.encode()).hexdigest()[:16], r.json()["etag"])

    # ---- expenses
    def test_expense_update_and_delete_respect_if_match(self):
        eid = self.new_expense()
        tag0 = self.expenses()[eid]["etag"]
        body = {"branch_id": self.main, "category": "maintenance", "description": "Cleaning 2", "amount": 30, "payment_method": "cash"}
        r1 = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h, "If-Match": tag0}, json=body)
        self.assertEqual(r1.status_code, 200, r1.text)
        stale = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h, "If-Match": tag0}, json={**body, "amount": 99})
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(self.expenses()[eid]["amount"], 30)
        self.assertEqual(self.c.delete(f"/api/finance/expenses/{eid}", headers={**self.h, "If-Match": tag0}).status_code, 412)
        self.assertIn(eid, self.expenses())
        ok = self.c.delete(f"/api/finance/expenses/{eid}", headers={**self.h, "If-Match": r1.json()["etag"]})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_expense_without_header_still_works(self):
        eid = self.new_expense("No header")
        body = {"branch_id": self.main, "category": "maintenance", "description": "No header 2", "amount": 11, "payment_method": "cash"}
        self.assertEqual(self.c.put(f"/api/finance/expenses/{eid}", headers=self.h, json=body).status_code, 200)
        self.assertEqual(self.c.delete(f"/api/finance/expenses/{eid}", headers=self.h).status_code, 200)

    def test_simultaneous_expense_saves_only_one_wins(self):
        import threading
        eid = self.new_expense("Race")
        tag = self.expenses()[eid]["etag"]
        codes = []

        def save(n):
            body = {"branch_id": self.main, "category": "maintenance", "description": f"Race {n}", "amount": 10 + n, "payment_method": "cash"}
            codes.append(self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h, "If-Match": tag}, json=body).status_code)

        ts = [threading.Thread(target=save, args=(i,)) for i in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(codes), [200] + [412] * 5)


if __name__ == "__main__":
    unittest.main()
