"""The one-off backfill freezes a closed month's journal once, keeps the difference it found, and changes nothing on a
second run.

The script is the only thing PR1 adds to the data path, so this is the test on that path: a dry run stores nothing at
all, a write run stores one row per journal entry of the month with `basis="backfilled"` and a log row for the month and
for the run, and a second write run freezes nothing and logs the month as skipped.

The month is worked the way a pharmacy works it - a shift, a sale, a close - inside `mock.patch("app.core.clock.now")`,
so the test never depends on what the demo seed happened to write this month."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_period_journal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pj.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import backfill_period_journal as backfill  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AccountingPeriodClose, Medicine, MedicineBatch, PeriodJournalBackfillLog, PeriodJournalEntry  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# the stored summary is short by this much, so the run has a difference to report and must keep it
SHORT = 12.34


class PeriodJournalBackfill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Frozen Journal", name_ar="دفتر", barcode="PJ-1", purchase_price=10,
                           selling_price=30, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PJ-1", quantity=100,
                                 purchase_price=10, selling_price=30, expiry_date=date(2028, 1, 1)))
            db.commit()
            cls.medicine_id = med.id
            last = clock.today().replace(day=1) - timedelta(days=1)
            cls.month = f"{last.year:04d}-{last.month:02d}"
            cls.worked = datetime(last.year, last.month, 20, 12, 0)
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, (login.status_code, login.text[:300])
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        with mock.patch("app.core.clock.now", return_value=cls.worked):
            shift = cls.c.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0}, headers=cls.h)
            assert shift.status_code == 200, (shift.status_code, shift.text[:300])
            sale = cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                "items": [{"medicine_id": cls.medicine_id, "quantity": 2}]})
            assert sale.status_code == 200, (sale.status_code, sale.text[:300])
            closed = cls.c.post(f"/api/shifts/{shift.json()['id']}/close", headers=cls.h,
                                json={"counted_cash": 60.0, "difference_reason": "counted short", "notes": ""})
            assert closed.status_code == 200, (closed.status_code, closed.text[:300])
        period = cls.c.post(f"/api/ledger/periods/{cls.month}/close", headers=cls.h, json={"note": "month end"})
        assert period.status_code == 200, (period.status_code, period.text[:300])
        # the month was closed before the freeze existed, and the summary it stored is short by SHORT: the script has to
        # keep that figure beside the one it computes, not replace it
        db = SessionLocal()
        try:
            row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == cls.month).one()
            summary = json.loads(row.summary)
            cls.stored_net = round(float(summary["net_income"]) - SHORT, 2)
            summary["net_income"] = cls.stored_net
            row.summary = json.dumps(summary)
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def run_script(self, *args):
        """Run the script's own entry point, with the arguments it would get from the shell."""
        saved, sys.argv = sys.argv, ["backfill_period_journal.py", *args]
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(backfill.main(), 0)
        finally:
            sys.argv = saved
        return out.getvalue()

    def counts(self):
        db = SessionLocal()
        try:
            return (db.query(PeriodJournalEntry).count(), db.query(PeriodJournalBackfillLog).count())
        finally:
            db.close()

    def log(self, action):
        db = SessionLocal()
        try:
            return db.query(PeriodJournalBackfillLog).filter(PeriodJournalBackfillLog.action == action).all()
        finally:
            db.close()

    def test_a_dry_run_prints_the_numbers_and_stores_nothing(self):
        before = self.counts()
        out = self.run_script()
        self.assertEqual(self.counts(), before, "a dry run wrote to the database")
        self.assertIn(self.month, out, "the dry run did not print the month")
        self.assertIn(str(self.stored_net), out, "the dry run did not print the summary stored at closing")
        self.assertIn("nothing written", out)

    def test_a_write_run_freezes_the_month_once_and_keeps_the_difference(self):
        out = self.run_script("--write")
        self.assertIn("froze 1", out)
        db = SessionLocal()
        try:
            rows = db.query(PeriodJournalEntry).filter(PeriodJournalEntry.month == self.month).all()
            self.assertTrue(rows, f"the write run stored no journal entries for {self.month}; the script printed:\n{out}")
            self.assertEqual({r.basis for r in rows}, {"backfilled"})
            self.assertEqual([r.seq for r in rows], list(range(1, len(rows) + 1)), "the entries are not numbered 1..n")
            self.assertTrue(rows[0].lines.startswith("[["), f"the lines are not JSON: {rows[0].lines[:40]}")
        finally:
            db.close()
        froze = self.log("froze")
        self.assertEqual([r.month for r in froze], [self.month])
        difference = self.log("difference")
        self.assertEqual(len(difference), 1, "the run did not record the difference it found")
        self.assertEqual(json.loads(difference[0].difference)["net_income"]["delta"], SHORT)
        self.assertEqual(json.loads(difference[0].stored_summary)["net_income"], self.stored_net,
                         "the stored figure was overwritten")

        before = self.counts()
        out = self.run_script("--write")
        self.assertIn("froze 0, skipped 1", out, "a second run froze the month again")
        self.assertEqual(self.counts()[0], before[0], "a second run stored more journal entries")
        self.assertEqual([r.month for r in self.log("skipped")], [self.month])


if __name__ == "__main__":
    unittest.main()
