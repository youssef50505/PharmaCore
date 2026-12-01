"""An owner's per-employee `page:reports` deny must close the role-gated Reports APIs, not only hide the menu entry.

Same class as the inventory/expirations page-deny fixes: the role gate alone left /api/reports/* open to an
employee whose Reports page the owner took away. Exports that live on another page (the expiry PDF on
Expirations, the notification log on Notifications, the financial PDF on Finance) keep their own page.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reportsdeny_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reportsdeny.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.guards import export_guard  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

REPORTS_ONLY_EXPORTS = ("sales", "inventory", "low_stock", "suppliers", "purchases", "daily_profit", "payables_aging")


class ReportsPageDeny(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for k, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            cls.h[k] = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': u, 'password': p}).json()['access_token']}"}
        users = cls.c.get("/api/users", headers=cls.h["admin"]).json()
        cls.pid = next(u["id"] for u in users if u["username"] == "pharmacist")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _set(self, deny, allow=()):
        r = self.c.put(f"/api/users/{self.pid}/permissions", headers=self.h["admin"], json={"allow": list(allow), "deny": deny})
        self.assertEqual(r.status_code, 200, r.text)

    def setUp(self):
        export_guard.reset()  # ten exports a minute is the shared limit

    def _get(self, path):
        return self.c.get(path, headers=self.h["pharmacist"])

    def test_reports_page_deny_closes_the_report_apis(self):
        self._set([])
        for path in ("/api/reports/analytics", "/api/reports/expiry-by-branch", "/api/reports/export?report_type=sales&fmt=xlsx"):
            self.assertEqual(self._get(path).status_code, 200, path)
        self._set(["page:reports"])
        paths = [
            "/api/reports/analytics", "/api/reports/expiry-by-branch"]
        paths += [f"/api/reports/export?report_type={t}&fmt=xlsx" for t in REPORTS_ONLY_EXPORTS]
        for path in paths:
            r = self._get(path)
            self.assertEqual(r.status_code, 403, path)
            self.assertEqual(r.json()["code"], "page_forbidden", path)

    def test_employee_sales_follows_the_reports_page(self):
        self._set([], allow=["view_staff"])
        self.assertEqual(self._get("/api/reports/employee-sales").status_code, 200)
        self._set(["page:reports"], allow=["view_staff"])
        r = self._get("/api/reports/employee-sales")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "page_forbidden")

    def test_other_pages_keep_their_own_exports(self):
        self._set(["page:reports"])
        self.assertEqual(self._get("/api/reports/export?report_type=notifications&fmt=xlsx").status_code, 200)
        self.assertEqual(self._get("/api/reports/export?report_type=expired&fmt=xlsx").status_code, 200)
        self._set(["page:reports", "page:expirations"])
        r = self._get("/api/reports/export?report_type=expired&fmt=xlsx")
        self.assertEqual((r.status_code, r.json()["code"]), (403, "page_forbidden"))

    def test_owner_is_not_affected(self):
        self._set(["page:reports"])
        self.assertEqual(self.c.get("/api/reports/analytics", headers=self.h["admin"]).status_code, 200)
        self._set([])


if __name__ == "__main__":
    unittest.main()
