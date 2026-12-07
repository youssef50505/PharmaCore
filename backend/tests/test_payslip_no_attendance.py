"""A payslip for a full month with no attendance rows must not read as hours that do not multiply (#2197).

An employee with a monthly salary and no attendance records is paid the month: attendance_report_service sets
full_salary_no_attendance and pays the salary, which is right. The slip then printed "Pay basis: Hours worked",
"Total hours 0.00" and "Regular pay (0.00 h) 6,000" - a document that contradicts itself on its face, handed to
the employee and signed by the owner.

The expected figures here come from the row the slip is built from, never typed in.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.hr.payslip import pay_basis, payslip_blocks  # noqa: E402


def _row(**over):
    """The shape attendance_report_service hands the slip for one employee."""
    row = {
        "name_en": "EmpA", "name_ar": "ا", "role": "assistant", "schedule": "Morning (09:00 - 17:00)",
        "days_worked": 0, "hours": 0.0, "salary": 6000.0, "hourly_rate": 28.85, "regular_pay": 6000.0,
        "overtime_paid_hours": 0, "overtime_multiplier": 1.35, "overtime_pay": 0.0,
        "bonus_amount": 0.0, "allowance_amount": 0.0, "insurance_employee": 0.0, "income_tax": 0.0,
        "advance_lines": [], "late_count": 0, "late_minutes": 0, "early_leave_count": 0,
        "early_leave_minutes": 0, "absent_count": 0, "absence_pay": 0.0,
        "full_salary_no_attendance": True,
    }
    row.update(over)
    return row


def _lines(blocks, heading):
    return dict(dict(blocks)[heading])


class PayslipNoAttendanceTests(unittest.TestCase):
    def test_the_basis_says_the_month_was_paid_without_attendance(self):
        row = _row()
        self.assertEqual(pay_basis(row, True), "شهر كامل بدون سجل حضور")
        self.assertEqual(pay_basis(row, False), "Full month, no attendance records")
        self.assertEqual(_lines(payslip_blocks(row, True, "2026-12"), "بيانات الموظف")["أساس الأجر"],
                         "شهر كامل بدون سجل حضور")

    def test_no_line_reads_as_zero_hours_multiplied_by_a_rate(self):
        for ar, heading in ((True, "المستحقات"), (False, "Earnings")):
            labels = list(_lines(payslip_blocks(_row(), ar, "2026-12"), heading))
            for label in labels:
                self.assertFalse("أجر الساعات العادية" in label or "Regular pay (" in label,
                                 msg=f"a payslip for a month with no attendance still shows an hours line: {label}")
            self.assertIn("أجر الشهر (لا يوجد سجل حضور)" if ar else "Month pay (no attendance records)", labels)

    def test_the_pay_itself_is_untouched(self):
        row = _row()
        earn = _lines(payslip_blocks(row, True, "2026-12"), "المستحقات")
        self.assertTrue(earn["أجر الشهر (لا يوجد سجل حضور)"].startswith("٦٬٠٠٠٫٠٠"), earn["أجر الشهر (لا يوجد سجل حضور)"])
        self.assertTrue(earn["المرتب الأساسي"].startswith("٦٬٠٠٠٫٠٠"), earn["المرتب الأساسي"])

    def test_a_month_with_hours_keeps_the_hours_line(self):
        """The fix is for the no-attendance month only: an hourly month still shows its hours."""
        row = _row(full_salary_no_attendance=False, hours=160.0, days_worked=20, regular_pay=4616.0)
        labels = list(_lines(payslip_blocks(row, True, "2026-12"), "المستحقات"))
        self.assertTrue(any("أجر الساعات العادية" in label for label in labels), labels)
        self.assertEqual(pay_basis(row, True), "بالساعات")

    def test_pro_rata_still_wins_over_the_no_attendance_wording(self):
        """A leaver's month is pro rata; that is a different sentence and it stays."""
        row = _row(pro_rata=True, pro_rata_days=10, pro_rata_scheduled_days=22)
        self.assertEqual(pay_basis(row, True), "أجر نسبي 10 من 22 يوم")


if __name__ == "__main__":
    unittest.main()
