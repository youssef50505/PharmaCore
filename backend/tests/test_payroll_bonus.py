import unittest
from datetime import date

from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import AuditLog, PayrollBonus, User
from app.seed import seed_database
from app import clock


class PayrollBonusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.uid = db.query(User).filter(User.username == "delivery").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_0_month_lock(self):
        h = self.h["admin"]
        cur = clock.today().strftime("%Y-%m")
        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": cur}, headers=h).status_code, 409)  # not finished
        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": "2025-13"}, headers=h).status_code, 422)
        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": "2025-10"}, headers=self.h["shift"]).status_code, 403)
        self.assertEqual(self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": "2025-10", "amount": 100}, headers=h).status_code, 200)
        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": "2025-10", "note": "closed"}, headers=h).status_code, 200)
        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": "2025-10"}, headers=h).status_code, 409)
        r = self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": "2025-10", "amount": 999}, headers=h)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "payroll_month_locked"))
        self.assertEqual(self.c.get("/api/payroll/locks", headers=h).json()[0]["month"], "2025-10")
        self.assertEqual(self.c.post("/api/payroll/unlock", json={"month": "2025-10"}, headers=h).status_code, 422)  # reason needed
        self.assertEqual(self.c.post("/api/payroll/unlock", json={"month": "2025-10", "note": "typo"}, headers=h).status_code, 200)
        self.assertEqual(self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": "2025-10", "amount": 120}, headers=h).status_code, 200)
        db = SessionLocal()
        try:
            acts = {a.action for a in db.query(AuditLog).all()}
        finally:
            db.close()
        self.assertTrue({"PAYROLL_MONTH_LOCKED", "PAYROLL_MONTH_UNLOCKED"} <= acts)

    def test_1_set_and_report(self):
        month = clock.today().strftime("%Y-%m")
        r = self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": month, "amount": 500, "note": "مبيعات ممتازة"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rep = self.c.get(f"/api/attendance/report?month={month}", headers=self.h["admin"]).json()
        e = next(x for x in rep["employees"] if x["user_id"] == self.uid)
        self.assertEqual(e["bonus_amount"], 500.0)
        self.assertEqual(e["bonus_note"], "مبيعات ممتازة")
        self.assertIn("month_sales", e)
        db = SessionLocal()
        try:
            self.assertIsNotNone(db.query(AuditLog).filter(AuditLog.action == "PAYROLL_BONUS_SET").first())
        finally:
            db.close()

    def test_2_update_same_month(self):
        month = clock.today().strftime("%Y-%m")
        r = self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": month, "amount": 750, "note": "زيادة"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            rows = db.query(PayrollBonus).filter(PayrollBonus.user_id == self.uid, PayrollBonus.month == month).all()
            self.assertEqual(len(rows), 1)  # one row per employee per month
            self.assertEqual(rows[0].amount, 750.0)
        finally:
            db.close()

    def test_3_owner_only_and_hidden_from_others(self):
        month = clock.today().strftime("%Y-%m")
        r = self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": month, "amount": 100}, headers=self.h["shift"])
        self.assertEqual(r.status_code, 403)
        rep = self.c.get(f"/api/attendance/report?month={month}", headers=self.h["shift"]).json()
        self.assertNotIn("bonus_amount", rep["employees"][0])
        self.assertNotIn("month_sales", rep["employees"][0])

    def test_4_validation(self):
        month = clock.today().strftime("%Y-%m")
        self.assertEqual(self.c.put("/api/payroll/bonus", json={"user_id": 999999, "month": month, "amount": 100}, headers=self.h["admin"]).status_code, 404)
        self.assertEqual(self.c.put("/api/payroll/bonus", json={"user_id": self.uid, "month": month, "amount": -50}, headers=self.h["admin"]).status_code, 422)


if __name__ == "__main__":
    unittest.main()
