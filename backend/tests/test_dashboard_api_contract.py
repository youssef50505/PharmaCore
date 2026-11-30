"""API contract of the Dashboard page: summary, owner KPI, owner digest, my attendance.

Checks status codes, error envelope, query validation, role gating and response shape.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dashcontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'c.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}
ENVELOPE_KEYS = {"detail", "code", "request_id"}


class DashboardApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.h = login_headers(cls.client, LOGINS)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, path):
        return self.client.get(path, headers=self.h[role] if role else {})

    def assert_envelope(self, r, status, code=None):
        self.assertEqual(r.status_code, status, r.text)
        body = r.json()
        self.assertTrue(ENVELOPE_KEYS <= set(body), body)
        if code:
            self.assertEqual(body["code"], code)

    # ---- summary
    def test_summary_requires_login(self):
        self.assert_envelope(self.get(None, "/api/dashboard/summary"), 401)

    def test_summary_rejects_bad_period_with_envelope(self):
        for p in ("yearly", "", "DAILY", "daily;drop"):
            self.assert_envelope(self.get("admin", f"/api/dashboard/summary?period={p}"), 422)

    def test_summary_rejects_non_integer_branch(self):
        self.assert_envelope(self.get("admin", "/api/dashboard/summary?branch_id=abc"), 422)

    def test_summary_unknown_branch_is_404(self):
        self.assert_envelope(self.get("admin", "/api/dashboard/summary?branch_id=99999"), 404, "branch_not_found")

    def test_summary_each_period_has_stable_shape(self):
        for p in ("daily", "weekly", "monthly"):
            r = self.get("admin", f"/api/dashboard/summary?period={p}")
            self.assertEqual(r.status_code, 200, r.text)
            d = r.json()
            self.assertEqual(d["role_view"], "owner")
            for k in ("kpis", "sales_chart", "best_sellers"):
                self.assertIn(k, d)
            self.assertIsInstance(d["sales_chart"], list)

    def test_delivery_gets_empty_hours_shell(self):
        # the delivery screen reads /api/attendance/me instead; no pharmacy-wide number reaches him
        r = self.get("delivery", "/api/dashboard/summary")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"role_view": "hours"})

    def test_counter_role_never_sees_profit(self):
        d = self.get("cashier", "/api/dashboard/summary").json()
        self.assertNotIn("total_profit_today", d["kpis"])

    # ---- owner KPI / digest
    def test_owner_kpi_is_admin_only(self):
        self.assert_envelope(self.get(None, "/api/kpi/owner"), 401)
        for role in ("pharmacist", "cashier", "delivery"):
            self.assert_envelope(self.get(role, "/api/kpi/owner"), 403)
            self.assert_envelope(self.get(role, "/api/kpi/owner-digest"), 403)

    def test_owner_kpi_shape(self):
        d = self.get("admin", "/api/kpi/owner").json()
        for k in ("today", "yesterday", "last_week", "payment_split", "trend", "refunds", "top_staff", "shift_variance"):
            self.assertIn(k, d)
        self.assertEqual(len(d["trend"]), 7)

    def test_owner_kpi_unknown_branch_is_404_like_summary(self):
        self.assert_envelope(self.get("admin", "/api/kpi/owner?branch_id=99999"), 404, "branch_not_found")

    def test_owner_digest_unknown_branch_is_404_like_summary(self):
        self.assert_envelope(self.get("admin", "/api/kpi/owner-digest?branch_id=99999"), 404, "branch_not_found")

    def test_owner_kpi_and_digest_branch_outside_integer_range_is_404(self):
        for path in ("/api/kpi/owner", "/api/kpi/owner-digest"):
            for bad in (0, -1, 2 ** 31, 99999999999999):
                self.assert_envelope(self.get("admin", f"{path}?branch_id={bad}"), 404, "branch_not_found")

    def test_owner_digest_period_validation_and_shape(self):
        self.assert_envelope(self.get("admin", "/api/kpi/owner-digest?period=monthly"), 422)
        for p in ("daily", "weekly"):
            d = self.get("admin", f"/api/kpi/owner-digest?period={p}").json()
            self.assertEqual(d["period"], p)
            for k in ("sales", "prev_sales", "drawer_variance", "low_stock_count", "expiry", "pending_approvals"):
                self.assertIn(k, d)

    # ---- my attendance (delivery dashboard)
    def test_my_attendance_validates_month(self):
        self.assert_envelope(self.get("delivery", "/api/attendance/me?month=2026-1"), 422)
        self.assert_envelope(self.get("delivery", "/api/attendance/me?month=abcd-ef"), 422)

    def test_my_attendance_impossible_month_is_client_error_not_500(self):
        for m in ("2026-13", "2026-00"):
            r = self.get("delivery", f"/api/attendance/me?month={m}")
            self.assertIn(r.status_code, (400, 422), (m, r.status_code, r.text))
            self.assertTrue(ENVELOPE_KEYS <= set(r.json()))

    def test_my_attendance_ok_for_every_role(self):
        for role in LOGINS:
            self.assertEqual(self.get(role, "/api/attendance/me").status_code, 200, role)


if __name__ == "__main__":
    unittest.main()
