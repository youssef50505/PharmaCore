"""Pagination contract for list endpoints in the staff/finance/audit areas:
limit+offset are accepted, over-max is rejected (422), ordering is stable across pages,
and a full max-size page stays under a byte budget."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pag.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core import clock  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Branch, EmployeeAdvance, Leave, Medicine, StockTransfer, User, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

MAX_PAGE = 1000


class PaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id = admin.id
            cls.branch_id = db.query(Branch).first().id
            cls.med_id = db.query(Medicine).first().id
            today = clock.today()
            # enough rows to page through on every endpoint under test
            for i in range(5):
                db.add(Attendance(user_id=cls.admin_id, branch_id=cls.branch_id,
                                  work_date=today - timedelta(days=i + 1),
                                  check_in=clock.now(), status="present"))
                db.add(Leave(user_id=cls.admin_id, branch_id=cls.branch_id,
                             date_from=today - timedelta(days=i + 1), date_to=today - timedelta(days=i + 1),
                             kind="vacation"))
                db.add(EmployeeAdvance(user_id=cls.admin_id, amount=100.0 + i,
                                       advance_date=today - timedelta(days=i + 1), installments=1))
                db.add(WorkSession(user_id=cls.admin_id, branch_id=cls.branch_id,
                                   started_at=clock.now() - timedelta(hours=i + 2),
                                   last_activity_at=clock.now() - timedelta(hours=i + 1),
                                   ended_at=clock.now() - timedelta(hours=i + 1),
                                   status="closed"))
                db.add(StockTransfer(transfer_number=f"PAG-T-{i}", from_branch_id=cls.branch_id,
                                     to_branch_id=cls.branch_id, medicine_id=cls.med_id,
                                     quantity=1, created_by=cls.admin_id,
                                     created_at=clock.now() - timedelta(minutes=i)))
            # two rows sharing one work_date: proves the id tiebreak keeps pages from overlapping
            for j in range(2):
                db.add(Attendance(user_id=cls.admin_id, branch_id=cls.branch_id,
                                  work_date=today - timedelta(days=10),
                                  check_in=clock.now(), status="present"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_limit_offset_accepted_and_pages_do_not_overlap(self):
        for path, key in [("/api/attendance", None), ("/api/sessions", "sessions"),
                          ("/api/leaves", None), ("/api/advances", "advances"),
                          ("/api/branches/transfers", None), ("/api/users", None)]:
            p1 = self.c.get(f"{path}?limit=1", headers=self.h)
            self.assertEqual(p1.status_code, 200, f"{path}: {p1.text}")
            p2 = self.c.get(f"{path}?limit=1&offset=1", headers=self.h)
            self.assertEqual(p2.status_code, 200, f"{path}: {p2.text}")
            rows1, rows2 = p1.json(), p2.json()
            if key:
                rows1, rows2 = rows1[key], rows2[key]
            self.assertEqual(len(rows1), 1, f"{path} limit=1")
            self.assertEqual(len(rows2), 1, f"{path} offset=1")
            self.assertNotEqual(rows1[0]["id"], rows2[0]["id"], f"{path} pages overlap")

    def test_over_max_and_bad_params_rejected(self):
        for path in ["/api/attendance", "/api/sessions", "/api/leaves", "/api/advances",
                     "/api/branches/transfers", "/api/users", "/api/attendance/review",
                     f"/api/users/{self.admin_id}/salary-history"]:
            r = self.c.get(f"{path}?limit={MAX_PAGE + 1}", headers=self.h)
            self.assertEqual(r.status_code, 422, f"{path} over max must be rejected, got {r.status_code}")
            r = self.c.get(f"{path}?limit=0", headers=self.h)
            self.assertEqual(r.status_code, 422, f"{path} limit=0 must be rejected, got {r.status_code}")
            r = self.c.get(f"{path}?offset=-1", headers=self.h)
            self.assertEqual(r.status_code, 422, f"{path} negative offset must be rejected, got {r.status_code}")

    def test_same_day_rows_paginate_without_overlap(self):
        seen = set()
        for off in range(4):
            rows = self.c.get(f"/api/attendance?limit=1&offset={off}", headers=self.h).json()
            self.assertEqual(len(rows), 1)
            self.assertNotIn(rows[0]["id"], seen, "page repeats a row: unstable ordering")
            seen.add(rows[0]["id"])

    def test_max_page_stays_under_size_budget(self):
        db = SessionLocal()
        try:
            base = date(2021, 1, 1)
            db.add_all([
                Attendance(user_id=self.admin_id, branch_id=self.branch_id,
                           work_date=base + timedelta(days=i), check_in=clock.now(), status="present",
                           notes="size-budget row")
                for i in range(MAX_PAGE + 50)
            ])
            db.commit()
        finally:
            db.close()
        r = self.c.get(f"/api/attendance?limit={MAX_PAGE}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()), MAX_PAGE, "a full max page must be served, not clamped")
        self.assertLessEqual(len(r.content), 1_000_000, f"max page too big: {len(r.content)} bytes")


if __name__ == "__main__":
    unittest.main()
