"""A stocktake count books its net variance into the ledger on the day it happens (`ledger.STOCK_LOSS_MOVEMENTS`), so a
month the owner closed must refuse it before anything is written (#2145 G8), and a count in an open month still goes
through. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stocktake_closed_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'st.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StocktakeClosedMonth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        prev = clock.today().replace(day=1) - timedelta(days=1)
        cls.month = f"{prev.year:04d}-{prev.month:02d}"
        cls.first, cls.last = f"{cls.month}-01", prev.isoformat()
        cls.worked = datetime(prev.year, prev.month, 20, 12, 0)
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch)
                 .filter(MedicineBatch.status == "active", MedicineBatch.quantity > 3)
                 .order_by(MedicineBatch.purchase_price.asc()).first())
            cls.batch, cls.qty = b.id, b.quantity
        finally:
            db.close()
        cls.ok(cls.c.post(f"/api/ledger/periods/{cls.month}/close", headers=cls.h, json={"note": "month end"}))
        cls.before = cls.tb()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def ok(cls, r):
        assert r.status_code == 200, (r.status_code, r.text[:300])
        return r.json()

    @classmethod
    def tb(cls):
        return json.dumps(cls.ok(cls.c.get(f"/api/ledger/trial-balance?date_from={cls.first}&date_to={cls.last}",
                                           headers=cls.h)), sort_keys=True)

    @classmethod
    def journal(cls):
        return json.dumps(cls.ok(cls.c.get(f"/api/ledger/journal?date_from={cls.first}&date_to={cls.last}",
                                           headers=cls.h)), sort_keys=True)

    def count(self, day, quantity):
        with mock.patch("app.core.clock.now", return_value=datetime(day.year, day.month, day.day, 12, 0)):
            return self.c.post("/api/inventory/stocktake", headers=self.h, json=[{
                "batch_id": self.batch, "physical_quantity": quantity, "reason": "short count"}])

    def test_a_count_in_an_open_month_still_goes_through(self):
        """The guard is not a blanket refusal: a count booked today, in a month that is open, is recorded as before."""
        r = self.count(clock.today(), self.qty - 2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["adjusted_count"], 1)

    def test_a_stocktake_cannot_be_booked_into_a_closed_month(self):
        """The count's variance is a ledger entry, so a closed month must refuse it and nothing may be written."""
        journal_before = self.journal()
        r = self.count(self.worked.date(), self.qty - 1)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        self.assertIn("The owner can reopen it to record it", r.json()["detail"])
        self.assertEqual(self.journal(), journal_before, "a refused count wrote a journal entry into a closed month")
        self.assertEqual(self.tb(), self.before, "the closed month moved")


if __name__ == "__main__":
    unittest.main()
