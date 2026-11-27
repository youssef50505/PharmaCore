"""A non-owner in branch 1 must not read or change branch 2's shifts, drawer, cash-outs, leaves, attendance,
expenses, sessions or staff, even when the owner has granted him every staff and finance permission."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_scope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'scope.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Attendance, CashOutRequest, Expense, Leave, SalaryHistory, Shift, User,  # noqa: E402
                        WorkSession)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class BranchScopingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # branch-1 actor: shift manager with every grantable staff/finance permission
            actor = db.query(User).filter(User.username == "shift").one()
            assert actor.branch_id == 1
            actor.perm_allow = json.dumps(["manage_staff", "view_staff", "finance"])
            b2 = User(username="b2staff", full_name_en="B2 Staff", full_name_ar="موظف", password_hash=sec.hash_password("b2pass123"),
                      role="pharmacist", branch_id=2, salary=5000.0, is_active=True)
            db.add(b2)
            db.flush()
            now = clock.now()
            sh_open = Shift(branch_id=2, opened_by=b2.id, opening_cash=100.0, status="open")
            sh_closed = Shift(branch_id=2, opened_by=b2.id, opening_cash=50.0, status="closed", closed_by=b2.id,
                              closed_at=now, expected_cash=50.0, counted_cash=50.0, difference=0.0)
            db.add_all([sh_open, sh_closed])
            db.flush()
            co = CashOutRequest(shift_id=sh_open.id, branch_id=2, category="Misc", description="b2 cash out", amount=900.0,
                                requested_by=b2.id, status="pending")
            lv = Leave(user_id=b2.id, branch_id=2, date_from=clock.today(), date_to=clock.today(), kind="vacation")
            at = Attendance(user_id=b2.id, branch_id=2, work_date=clock.today(), check_in=now, status="present")
            ex = Expense(branch_id=2, category="Rent", description="b2 rent", amount=1234.0, recorded_by=b2.id)
            ws = WorkSession(user_id=b2.id, branch_id=2, status="closed", ended_at=now, counted_end=now)
            db.add_all([co, lv, at, ex, ws])
            db.add(SalaryHistory(user_id=b2.id, old_salary=4000.0, new_salary=5000.0, changed_by=1))
            db.commit()
            cls.ids = dict(b2=b2.id, shift_open=sh_open.id, shift_closed=sh_closed.id, cash_out=co.id, leave=lv.id,
                           att=at.id, expense=ex.id, session=ws.id)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "shift", "shift123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def denied(self, method, path, body=None):
        r = self.c.request(method, path, headers=self.h, json=body if body is not None else None)
        self.assertIn(r.status_code, (403, 404), f"{method} {path} -> {r.status_code} {r.text[:160]}")

    def test_positive_control_own_branch_works(self):
        r = self.c.get("/api/shifts", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get("/api/leaves", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_other_branch_shift_endpoints(self):
        i = self.ids
        self.denied("GET", f"/api/shifts/{i['shift_open']}/summary")
        self.denied("GET", f"/api/shifts/{i['shift_open']}/cash-out-requests")
        self.denied("POST", f"/api/shifts/{i['shift_open']}/close", {"counted_cash": 100})
        self.denied("POST", f"/api/shifts/{i['shift_closed']}/reopen", {"reason": "audit check from another branch"})
        self.denied("POST", f"/api/shifts/{i['shift_open']}/handover", {"to_user_id": 1, "counted_cash": 100, "note": "x"})
        self.denied("POST", f"/api/shifts/{i['shift_open']}/cash-out",
                    {"category": "other", "description": "steal", "amount": 5})
        self.denied("DELETE", f"/api/shifts/{i['shift_open']}/cash-out/1")
        for action in ("approve", "reject"):
            self.denied("POST", f"/api/cash-out-requests/{i['cash_out']}/{action}", {"note": "checking another branch, should be denied"})
        self.denied("DELETE", f"/api/cash-out-requests/{i['cash_out']}")

    def test_shift_list_has_no_other_branch(self):
        for r in self.c.get("/api/shifts?branch_id=1", headers=self.h).json():
            self.assertEqual(r.get("branch_id"), 1)
        self.denied("GET", "/api/shifts?branch_id=2")

    def test_other_branch_people_and_money(self):
        i = self.ids
        self.denied("DELETE", f"/api/leaves/{i['leave']}")
        self.denied("PUT", f"/api/attendance/{i['att']}", {"status": "absent"})
        self.denied("PUT", f"/api/finance/expenses/{i['expense']}",
                    {"branch_id": 1, "category": "rent", "description": "x", "amount": 1})
        self.denied("DELETE", f"/api/finance/expenses/{i['expense']}")
        self.denied("GET", f"/api/users/{i['b2']}/salary-history")
        self.denied("PUT", f"/api/users/{i['b2']}", {"full_name_en": "Hacked"})
        self.denied("PUT", f"/api/users/{i['b2']}/permissions", {"allow": ["finance"], "deny": []})
        self.denied("DELETE", f"/api/auth/pin/{i['b2']}")
        self.denied("POST", f"/api/sessions/{i['session']}/correct", {"ended_at": clock.now().isoformat(), "reason": "cross branch correction attempt"})

    def test_lists_never_show_other_branch_rows(self):
        i = self.ids
        for path in ("/api/users", "/api/leaves", "/api/attendance", "/api/attendance/daily", "/api/attendance/review",
                     "/api/finance/expenses", "/api/finance/summary", "/api/sessions", "/api/shifts"):
            r = self.c.get(path, headers=self.h)
            if r.status_code != 200:
                continue
            text = r.text
            self.assertNotIn("b2staff", text, path)
            self.assertNotIn("b2 rent", text, path)
            self.assertNotIn("b2 cash out", text, path)

    def test_expiry_by_branch_only_own_branch(self):
        h = login(self.c, "inventory", "inv123")  # inventory manager, branch 2
        r = self.c.get("/api/reports/expiry-by-branch", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({b["branch_id"] for b in r.json()["branches"]}, {2})
        ha = login(self.c, "admin", "admin123")
        self.assertEqual({b["branch_id"] for b in self.c.get("/api/reports/expiry-by-branch", headers=ha).json()["branches"]}, {1, 2, 3})

    def test_branch_overview_and_edit_are_owner_only(self):
        self.denied("GET", "/api/branches/2/overview")
        self.denied("GET", "/api/branches/1/overview")
        self.denied("PATCH", "/api/branches/2", {"name_en": "Renamed"})

    def test_audit_logs_owner_only(self):
        self.assertEqual(self.c.get("/api/security/audit-logs", headers=self.h).status_code, 403)
        self.assertEqual(self.c.get("/api/security/audit-logs/export", headers=self.h).status_code, 403)
        self.assertEqual(self.c.get("/api/payroll/payslips", headers=self.h).status_code, 403)
        self.assertEqual(self.c.put("/api/payroll/bonus", headers=self.h, json={"user_id": self.ids["b2"], "month": "2026-11", "amount": 100}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
