"""Server errors are stored with severity 'error'. The audit viewer and export must accept that severity as a filter
and the Arabic export must label it, instead of answering 422 or printing the raw word (D65)."""
import unittest

from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models import AuditLog
from app.modules.platform.seed import seed_database


class AuditSeverityErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(AuditLog(username="system", action="SERVER_ERROR", entity_type="request", entity_id="r1",
                            details="GET /x: ValueError", severity="error"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_viewer_filters_by_error_severity(self):
        r = self.c.get("/api/security/audit-logs?severity=error", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([x["action"] for x in r.json()], ["SERVER_ERROR"])

    def test_arabic_export_labels_the_error_severity(self):
        r = self.c.get("/api/security/audit-logs/export?severity=error&lang=ar", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertIn("خطأ", r.content.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
