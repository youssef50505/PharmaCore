"""The data-integrity scan: clean data passes, each kind of bad row is found, it is owner-only and changes nothing."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_integ_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'integ.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from sqlalchemy import event  # noqa: E402


@event.listens_for(engine, "connect")
def _allow_bad_rows(dbapi_conn, _rec):  # old files can hold rows the new CHECKs forbid; this test plants them on purpose
    if engine.dialect.name == "sqlite":
        dbapi_conn.execute("PRAGMA ignore_check_constraints=ON")


engine.dispose()
from app.modules.platform.integrity import build_report  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AdvanceInstallment, Attendance, Branch, Customer, EmployeeAdvance, Expense, Leave, MedicineBatch, PayrollBonus,
    Shift, User,
)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def found(report):
    return {r["key"]: r for r in report["results"] if r["count"]}


class IntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        if engine.dialect.name == "postgresql":  # same reason: drop the value CHECKs for this scratch schema
            from app.core import db_constraints as dc
            with engine.begin() as conn:
                for table, checks in dc.VALUE_CHECKS.items():
                    for name, _c in checks:
                        conn.exec_driver_sql(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)

    def test_1_clean_seed_is_ok(self):
        db = SessionLocal()
        try:
            r = build_report(db)
        finally:
            db.close()
        self.assertTrue(r["ok"], found(r))
        self.assertEqual(r["errors"], 0)
        self.assertGreater(r["checks_run"], 25)
        # A database built from nothing must pass the scan silently, warnings included. `ok` only means no errors, and
        # that hole is how the demo seed shipped 60 sales with no stock movement and two customers whose debt nothing
        # explained: `ok` stayed true, so the guard passed, and the first scan an owner ever ran listed 60 rows they
        # were meant to ignore. A warning on day one teaches people to skip the scan (#1067, #1506 fixed the data;
        # this keeps it fixed).
        self.assertEqual(r["warnings"], 0, found(r))
        self.assertEqual(found(r), {})

    def test_2_each_problem_is_found_and_nothing_is_changed(self):
        from sqlalchemy.orm import Session

        conn = engine.connect()
        # this connection only: the orphans below need foreign keys off (SQLite pragma, PostgreSQL replica role)
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF" if engine.dialect.name == "sqlite" else "SET session_replication_role = replica")
        db = Session(bind=conn)
        now = clock.now()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            b = Branch(name_en="Dead", name_ar="موقوف", code="DEAD", is_active=False)
            db.add(b); db.flush()
            db.add(User(username="onDead", full_name_en="x", full_name_ar="x", password_hash="x", role="pharmacist", branch_id=b.id, is_active=True, salary=-5))
            db.add(Shift(branch_id=1, opened_by=admin.id, opened_at=now - timedelta(hours=3), closed_at=now - timedelta(hours=5), status="closed", opening_cash=10))
            db.add(Shift(branch_id=2, opened_by=admin.id, opened_at=now - timedelta(days=2), status="open", opening_cash=-1))
            adv = EmployeeAdvance(user_id=admin.id, amount=300, advance_date=clock.today(), installments=3)
            db.add(adv); db.flush()
            db.add_all([AdvanceInstallment(advance_id=adv.id, period="2026-11", amount=100), AdvanceInstallment(advance_id=adv.id, period="2026-12", amount=100)])
            db.add(AdvanceInstallment(advance_id=9999, period="2026-11", amount=5))
            db.add(Expense(branch_id=1, category="x", description="neg", amount=-3))
            db.add(Expense(branch_id=9999, category="x", description="orph", amount=3))
            db.add(PayrollBonus(user_id=9999, month="2026-11", amount=-1))
            db.add(Leave(user_id=admin.id, branch_id=1, date_from=date(2026, 11, 10), date_to=date(2026, 11, 5)))
            db.add(Attendance(user_id=admin.id, branch_id=1, check_in=now, check_out=now - timedelta(hours=1)))
            db.add(MedicineBatch(medicine_id=9999, branch_id=1, batch_number="B", expiry_date=date(2030, 1, 1), quantity=2))
            db.add(Customer(name_en="debtor", phone="01999999999", debt_balance=-10))
            db.commit()
            conn.commit()
            counts_before = {m.__tablename__: db.query(m).count() for m in (User, Shift, EmployeeAdvance, Expense, Leave)}
            r = build_report(db)
            counts_after = {m.__tablename__: db.query(m).count() for m in (User, Shift, EmployeeAdvance, Expense, Leave)}
        finally:
            db.close()
            if engine.dialect.name != "sqlite":
                conn.exec_driver_sql("RESET session_replication_role")  # the connection goes back to the pool
                conn.commit()
            conn.close()
        self.assertEqual(counts_before, counts_after)
        f = found(r)
        for key in (
            "users_inactive_branch", "users_negative_salary", "shifts_closed_before_open", "shifts_open_over_a_day", "shifts_negative_cash",
            "advances_installments_dont_add_up", "advances_wrong_installment_count", "installments_orphan", "expenses_bad_amount",
            "expenses_orphan", "payroll_bonus_orphan", "payroll_bonus_negative", "leaves_end_before_start", "attendance_out_before_in",
            "batches_orphan", "customers_negative_debt",
        ):
            self.assertIn(key, f, key)
            self.assertGreaterEqual(f[key]["count"], 1)
            self.assertTrue(f[key]["sample_ids"])
        self.assertFalse(r["ok"])
        self.assertEqual(f["users_inactive_branch"]["severity"], "warning")
        self.assertEqual(f["advances_installments_dont_add_up"]["severity"], "error")

    def test_3_endpoint_is_owner_only_and_json(self):
        owner = login(self.c, "admin", "admin123")
        r = self.c.get("/api/admin/data-integrity", headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["read_only"])
        self.assertIn("results", body)
        cashier = login(self.c, "cashier", "cash123")
        self.assertEqual(self.c.get("/api/admin/data-integrity", headers=cashier).status_code, 403)
        self.assertEqual(self.c.get("/api/admin/data-integrity").status_code, 401)

    def test_4_script_exit_code(self):
        import subprocess

        env = dict(os.environ, DATABASE_URL=engine.url.render_as_string(hide_password=False))
        p = subprocess.run([sys.executable, "scripts/check_integrity.py"], cwd=str(Path(__file__).resolve().parent.parent), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)  # test_2 left bad rows in this database
        self.assertIn("errors", p.stdout)


if __name__ == "__main__":
    unittest.main()
