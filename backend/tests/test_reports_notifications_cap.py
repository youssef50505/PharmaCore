"""Notifications log export: a list cut at the row cap says so, in the language of the export. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_notifcap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'notifcap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Notification  # noqa: E402
from app.modules.analytics import report_export  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import app_now, login_headers  # noqa: E402


class NotificationsExportCapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Notification).delete()
            # The export window ends at clock.today(), and the suite freezes that clock (tests/conftest.py). A host
            # datetime.now() lands after the frozen window on CI and the export answers "No records found" (#2764).
            now = app_now()
            for i in range(5):
                db.add(Notification(title_en=f"N{i}", title_ar=f"إشعار {i}", message_en="m", message_ar="م", category="system", severity="info", created_at=now))
            db.commit()
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.h = login_headers(cls.client, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows(self, lang):
        export_guard.reset()
        r = self.client.get(f"/api/reports/export?report_type=notifications&fmt=xlsx&lang={lang}", headers=self.h)
        self.assertEqual(r.status_code, 200)
        return [[c for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)]

    def test_cut_list_carries_a_note_in_both_languages(self):
        with mock.patch.object(report_export, "NOTIFICATIONS_EXPORT_CAP", 3):
            en = " ".join(str(c) for row in self.rows("en") for c in row if c)
            ar = " ".join(str(c) for row in self.rows("ar") for c in row if c)
        self.assertIn("Showing the latest 3 of 5", en)
        self.assertIn("معروض آخر 3 من 5", ar)

    def test_complete_list_has_no_note(self):
        text = " ".join(str(c) for row in self.rows("en") for c in row if c)
        self.assertNotIn("Showing the latest", text)


if __name__ == "__main__":
    unittest.main()
