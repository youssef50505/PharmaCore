"""A huge number in a query (id, offset) is a 400 `value_out_of_range`, never a 500."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_oor_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

HUGE = "99999999999999999999"


class OutOfRangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        t = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": "Bearer " + t}

    def test_huge_numbers_never_500(self):
        # SQLite refuses the number (400); PostgreSQL may compare it as numeric and answer an empty 200. Never a 500.
        for url in (f"/api/finance/summary?branch_id={HUGE}", f"/api/finance/expenses?branch_id={HUGE}",
                    f"/api/reports/profit-loss?branch_id={HUGE}", f"/api/reports/vat?branch_id={HUGE}",
                    f"/api/purchases?offset={HUGE}", f"/api/leaves?user_id={HUGE}", f"/api/advances?offset={HUGE}",
                    f"/api/shifts?branch_id={HUGE}", f"/api/delivery/queue?branch_id={HUGE}"):
            r = self.c.get(url, headers=self.h)
            self.assertLess(r.status_code, 500, (url, r.text))
            if r.status_code == 400:  # value_out_of_range, or the endpoint's own check (branch_invalid) when it ran first
                self.assertIn(r.json()["code"], ("value_out_of_range", "branch_invalid"))

    def test_handler_answers_400_with_arabic(self):
        import asyncio
        import json

        from starlette.requests import Request

        from app.core.errors import out_of_range_exception_handler

        def call(lang):
            scope = {"type": "http", "method": "GET", "path": "/x", "query_string": b"",
                     "headers": [(b"accept-language", lang.encode())]}
            return asyncio.run(out_of_range_exception_handler(Request(scope), OverflowError("too big")))

        en, ar = call("en"), call("ar")
        self.assertEqual(en.status_code, 400)
        self.assertEqual(json.loads(en.body)["code"], "value_out_of_range")
        self.assertIn("رقم", json.loads(ar.body)["detail"])


if __name__ == "__main__":
    unittest.main()
