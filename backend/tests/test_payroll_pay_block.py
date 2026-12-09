"""pay_block money rules: hourly from the divisor setting, overtime only past the employee's own limit,
the employee's multiplier beats the day/night default, and the total is always the sum of the printed lines.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payblock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payblock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import SystemSetting  # noqa: E402
from app.modules.hr.attendance_report_service import PAYROLL_DIVISOR_KEY, build_report, pay_block, pay_settings  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import dec  # noqa: E402


def emp(salary=5200.0, schedule="", mult=None, limit=None):
    return SimpleNamespace(salary=salary, shift_schedule=schedule, overtime_multiplier=mult, overtime_limit_hours=limit)


class PayBlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.db = SessionLocal()
        self.set_divisor(208)  # every test starts from the default divisor

    def tearDown(self):
        self.db.close()

    def set_divisor(self, value):
        row = self.db.query(SystemSetting).filter(SystemSetting.key == PAYROLL_DIVISOR_KEY).first()
        if row is None:
            self.db.add(SystemSetting(key=PAYROLL_DIVISOR_KEY, value=str(value)))
        else:
            row.value = str(value)
        self.db.commit()

    def test_hourly_rate_comes_from_the_divisor_setting(self):
        self.set_divisor(200)
        b = pay_block(self.db, emp(salary=4000.0), 100.0)
        self.assertEqual(b["hourly_rate"], 20.0)
        self.assertEqual(b["regular_pay"], 2000.0)
        self.assertEqual(b["overtime_pay"], 0.0)
        self.assertEqual(b["total_pay"], 2000.0)

    def test_hours_exactly_at_the_limit_are_all_regular(self):
        b = pay_block(self.db, emp(salary=5200.0, limit=180), 180.0)  # default divisor 208 -> hourly 25
        self.assertEqual(b["hourly_rate"], 25.0)
        self.assertEqual(b["overtime_paid_hours"], 0.0)
        self.assertEqual(b["total_pay"], 4500.0)

    def test_overtime_past_the_limit_uses_the_employee_multiplier(self):
        b = pay_block(self.db, emp(salary=5200.0, mult=2.0, limit=100), 110.0)
        self.assertEqual(b["regular_pay"], 2500.0)          # 100 h * 25
        self.assertEqual(b["overtime_paid_hours"], 10.0)
        self.assertEqual(b["overtime_pay"], 500.0)          # 10 h * 25 * 2.0
        self.assertEqual(b["total_pay"], 3000.0)

    def test_night_default_multiplier_beats_day(self):
        day = pay_block(self.db, emp(salary=5200.0, schedule="09:00-17:00", limit=100), 101.0)
        night = pay_block(self.db, emp(salary=5200.0, schedule="14:00-22:00", limit=100), 101.0)
        self.assertEqual(day["overtime_multiplier"], 1.35)
        self.assertEqual(night["overtime_multiplier"], 1.7)
        self.assertAlmostEqual(day["overtime_pay"], round(25 * 1.35, 2))
        self.assertAlmostEqual(night["overtime_pay"], round(25 * 1.7, 2))

    def test_no_limit_means_no_overtime(self):
        b = pay_block(self.db, emp(salary=5200.0, limit=None), 300.0)
        self.assertEqual(b["overtime_paid_hours"], 0.0)
        self.assertEqual(b["total_pay"], b["regular_pay"])

    def test_total_is_always_the_sum_of_the_printed_lines(self):
        # odd numbers so rounding could drift if the total were computed separately
        b = pay_block(self.db, emp(salary=3333.33, mult=1.37, limit=77.7), 123.45)
        self.assertEqual(dec(b["total_pay"]), dec(round(b["regular_pay"] + b["overtime_pay"], 2)))
        # the pay lines are computed from the unrounded rate; hourly_rate is the display rounding
        self.assertEqual(dec(b["regular_pay"]), dec(round(3333.33 / 208 * 77.7, 2)))
        self.assertEqual(dec(b["overtime_pay"]), dec(round(3333.33 / 208 * 1.37 * 45.75, 2)))

    def test_passed_settings_match_self_read_settings(self):
        self.set_divisor(200)
        e = emp(salary=5200.0, schedule="14:00-22:00", limit=100)
        self.assertEqual(pay_block(self.db, e, 110.0), pay_block(self.db, e, 110.0, pay_settings(self.db)))

    def test_report_reads_pay_settings_once(self):
        """build_report used to read two SystemSetting rows per employee; now one query for the whole report."""
        from sqlalchemy import event
        from app.models import User

        admin = self.db.query(User).filter(User.username == "admin").first()
        hits: list[str] = []

        def _count(conn, cursor, statement, parameters, context, executemany):
            if "system_settings" in statement.lower():
                hits.append(statement)

        event.listen(engine, "before_cursor_execute", _count)
        try:
            build_report(self.db, admin, None, None, 10)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        self.assertLessEqual(len(hits), 1, f"expected one settings read for the whole report, got {len(hits)}")


if __name__ == "__main__":
    unittest.main()