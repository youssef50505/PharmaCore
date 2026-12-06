"""Simultaneous skip / cancel / settle on one advance must act once: one skipped installment and one new
installment at the end (the schedule still adds up to the advance), no double settle."""
import contextlib
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_race_adv_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'raceadv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AdvanceInstallment, AuditLog, EmployeeAdvance, PayrollMonthLock  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def burst(fn, n=8, what="request", limit=60):
    """Fire n requests at once and wait for all of them, but never for ever.

    A thread still waiting on a lock when the limit runs out used to hang this process until the CI job's
    own timeout, which said nothing about which test or which thread was stuck. Now the burst fails with
    the stuck thread named, and the threads are daemons so a stuck one cannot keep the interpreter alive
    after that failure.
    """
    out, gate = [], threading.Barrier(n)

    def go():
        gate.wait(timeout=limit)
        out.append(fn())

    ts = [threading.Thread(target=go, name=f"{what}-{i}", daemon=True) for i in range(n)]
    [t.start() for t in ts]
    for t in ts:
        t.join(limit)
    stuck = [t.name for t in ts if t.is_alive()]
    if stuck:
        raise AssertionError(
            f"{len(stuck)} of {n} {what} threads were still waiting after {limit}s: {stuck}. "
            "One of them is blocked on a lock that never came back."
        )
    return out


def schedule(advance_id):
    db = SessionLocal()
    try:
        rows = db.query(AdvanceInstallment).filter(AdvanceInstallment.advance_id == advance_id).all()
        return [(r.period, r.status, float(r.amount)) for r in rows]
    finally:
        db.close()


def audits(action, entity_id):
    db = SessionLocal()
    try:
        return db.query(AuditLog).filter(AuditLog.action == action, AuditLog.entity_id == str(entity_id)).count()
    finally:
        db.close()


class RaceAdvanceTests(unittest.TestCase):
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
        cls.h = login(cls.c, "admin", "admin123")

    def make(self, note, amount=300, installments=3, day="2026-04-10"):
        r = self.c.post("/api/advances", headers=self.h, json={"user_id": 2, "amount": amount, "advance_date": day,
                                                               "installments": installments, "note": note})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_skip_burst_skips_once_and_adds_one_installment(self):
        a = self.make("skip-race")
        first = sorted(i["period"] for i in a["schedule"])[0]
        res = burst(lambda: self.c.post(f"/api/advances/{a['id']}/skip", headers=self.h, json={"period": first, "reason": "r"}), what="skip")
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(codes.count(200), 1, codes)
        rows = schedule(a["id"])
        self.assertEqual(len(rows), 4, rows)  # 3 original + exactly one moved to the end
        self.assertEqual(sum(1 for r in rows if r[1] == "skipped"), 1, rows)
        self.assertAlmostEqual(sum(r[2] for r in rows if r[1] != "skipped"), 300.0, places=2)
        self.assertEqual(audits("ADVANCE_INSTALLMENT_SKIPPED", a["id"]), 1)

    def test_cancel_burst_cancels_once(self):
        a = self.make("cancel-race", installments=2)
        res = burst(lambda: self.c.post(f"/api/advances/{a['id']}/cancel", headers=self.h, json={"reason": "r"}), what="cancel")
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(audits("ADVANCE_CANCELLED", a["id"]), 1)

    def test_settle_burst_pays_each_installment_once(self):
        a = self.make("settle-race", amount=200, installments=2, day="2026-08-10")
        period = sorted(i["period"] for i in a["schedule"])[0]
        db = SessionLocal()
        try:  # settle only records a month whose payroll is final (locked)
            db.add(PayrollMonthLock(month=period, locked_by=1, note="t"))
            db.commit()
        finally:
            db.close()
        res = burst(lambda: self.c.post("/api/advances/settle", headers=self.h, json={"period": period}), what="settle")
        self.assertNotIn(500, [r.status_code for r in res])
        counted = [r.json()["settled_installments"] for r in res]
        self.assertEqual(sum(counted), 1, counted)
        paid_total = sum(r.json()["total"] for r in res)
        self.assertAlmostEqual(paid_total, 100.0, places=2)  # one installment of 100 paid in total, never twice


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class RaceAdvanceAcrossWorkersTests(RaceAdvanceTests):
    """Same bursts with the per-process WRITE_LOCK disabled, standing in for several PostgreSQL workers:
    only the advisory lock stands between two skips."""

    def run(self, result=None):
        with mock.patch("app.modules.hr.api.advances.WRITE_LOCK", contextlib.nullcontext()):
            return super().run(result)


if __name__ == "__main__":
    unittest.main()
