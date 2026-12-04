"""A signed-out session cannot replay a stored money answer: the replay path runs before auth, so it must check the session itself (D63)."""
import unittest

from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models import Branch
from app.modules.platform.seed import seed_database


class IdempotencyAfterLogoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.branch = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_replay_after_logout_is_401(self):
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}", "Idempotency-Key": "k-logout"}
        body = {"branch_id": self.branch, "category": "other", "description": "after logout", "amount": 5}
        self.assertEqual(self.c.post("/api/finance/expenses", headers=h, json=body).status_code, 200)
        self.assertEqual(self.c.post("/api/auth/logout", headers=h).status_code, 200)
        plain = {"Authorization": h["Authorization"]}
        self.assertEqual(self.c.post("/api/finance/expenses", headers=plain, json=body).status_code, 401)
        r2 = self.c.post("/api/finance/expenses", headers=h, json=body)
        self.assertEqual(r2.status_code, 401, r2.text)


if __name__ == "__main__":
    unittest.main()
