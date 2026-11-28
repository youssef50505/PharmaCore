"""Idempotency-Key on money-moving POSTs + one bonus row per employee and month."""
import unittest
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core.database import Base, SessionLocal, engine
from app.core import clock  # noqa: E402
from app.main import app
from app.models import Branch, Expense, IdempotencyKey, PayrollBonus, User
from app.modules.platform.seed import seed_database


class IdempotencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.uid = db.query(User).filter(User.username == "delivery").first().id
            cls.branch = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.h2 = {}, {}
        for store, (u, p) in ((cls.h, ("admin", "admin123")), (cls.h2, ("shift", "shift123"))):
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            store["Authorization"] = f"Bearer {r.json()['access_token']}"

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _expense(self, key=None, amount=12.5, headers=None, desc="idem test"):
        h = dict(headers or self.h)
        if key:
            h["Idempotency-Key"] = key
        return self.c.post("/api/finance/expenses", headers=h, json={"branch_id": self.branch, "category": "other", "description": desc, "amount": amount})

    def _count(self, desc):
        db = SessionLocal()
        try:
            return db.query(Expense).filter(Expense.description == desc).count()
        finally:
            db.close()

    def test_1_replay_same_key_same_body(self):
        r1 = self._expense("k-replay-1", desc="replay one")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertNotIn("idempotent-replayed", r1.headers)
        r2 = self._expense("k-replay-1", desc="replay one")
        self.assertEqual((r2.status_code, r2.json()), (200, r1.json()))
        self.assertEqual(r2.headers.get("idempotent-replayed"), "true")
        self.assertEqual(self._count("replay one"), 1)

    def test_2_same_key_different_body_is_422(self):
        self.assertEqual(self._expense("k-diff", amount=10, desc="diff body").status_code, 200)
        r = self._expense("k-diff", amount=11, desc="diff body")
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "idempotency_key_reused"))

    def test_3_no_header_still_works_and_key_is_per_user(self):
        self.assertEqual(self._expense(desc="no header").status_code, 200)
        self.assertEqual(self._expense("k-user", desc="user a").status_code, 200)
        # another user with the same key string is a different key
        r = self._expense("k-user", desc="user b", headers=self.h2)
        self.assertNotEqual(r.headers.get("idempotent-replayed"), "true")

    def test_4_failed_request_is_not_stored(self):
        r = self._expense("k-fail", amount=0, desc="bad amount")
        self.assertEqual(r.status_code, 422)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(IdempotencyKey).filter(IdempotencyKey.key == "k-fail").count(), 0)
        finally:
            db.close()

    def test_5_expired_key_runs_again_and_bad_key_is_422(self):
        self.assertEqual(self._expense("k-old", desc="expiring").status_code, 200)
        db = SessionLocal()
        try:
            row = db.query(IdempotencyKey).filter(IdempotencyKey.key == "k-old").first()
            row.expires_at = clock.now() - timedelta(hours=1)
            db.commit()
        finally:
            db.close()
        r = self._expense("k-old", desc="expiring")
        self.assertNotEqual(r.headers.get("idempotent-replayed"), "true")
        self.assertEqual(self._expense("x" * 121, desc="long key").status_code, 422)

    def test_6_other_routes_ignore_the_header(self):
        r = self.c.get("/api/auth/me", headers={**self.h, "Idempotency-Key": "abc"})
        self.assertEqual(r.status_code, 200)

    def test_7_bonus_unique_per_employee_month(self):
        for amt in (100, 250):
            r = self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": "2025-09", "amount": amt}, headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            rows = db.query(PayrollBonus).filter(PayrollBonus.user_id == self.uid, PayrollBonus.month == "2025-09").all()
            self.assertEqual([b.amount for b in rows], [250.0])
            db.add(PayrollBonus(user_id=self.uid, month="2025-09", amount=1))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
