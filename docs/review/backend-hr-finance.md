# Review checklist: backend employees, shifts/rota, advances, payroll, finance, expenses, reports

Line-by-line review. Status: reviewed / findings / fixed (PR) or left (reason). Updated as the review goes.

| File | Status | Findings | Result |
| --- | --- | --- | --- |
| `routers/advances.py` | reviewed | No money or rounding bug: installments sum to the total, the last one takes the remainder; create is idempotent; skip, cancel and settle are serialized. Settling a month that has not started yet is allowed (owner choice, not changed). | clean |
| `routers/attendance_report.py` (payroll report, bonus, month lock, payslips) | reviewed | (1) Pay settings `payroll_hours_divisor`, `overtime_multiplier_day`, `overtime_multiplier_night` had no validation: "nan", "inf", "0" or a negative number turned into NaN or negative pay and a 500. (2) `month=0000-05` and `9999-12` crashed the report (500). | fixed: PR "Payroll inputs" (validators 1..744 and 1..10, bad stored values fall back to the default, months outside 2000..2100 give 400). Tests: `tests/test_payroll_review.py` |
| `settings_rules.py` | reviewed | Keys above were missing from `VALIDATORS`. | fixed in the same PR |
| `routers/rota.py` | reviewed | Overlap check handles the week wrap and overnight slots; copy/sync are serialized and audited. `/api/rota/compare` crashed on a year it cannot compute (see month bounds). Rota slots of deactivated employees still show in the owner's list (cosmetic, left). | fixed: PR "Month bounds" |
| `routers/leaves.py` | reviewed | Permission rules, overlap, branch scope and audit are right. `?month=0000-05` crashed. | fixed: PR "Month bounds" |
| `session_hours.py`, `routers/session_hours.py` | reviewed | Union of overlapping rows is correct. `?month=9999-12` overflowed. | fixed: PR "Month bounds" |
| `routers/report_extras.py` (month bounds), `routers/admin.py` `/api/attendance/me` | reviewed | Same month crash. | fixed: PR "Month bounds" (new `monthcheck.py`, test `tests/test_month_bounds.py` covers 7 endpoints) |
| `routers/admin.py` finance summary, expenses CRUD | reviewed | Period bounds, Decimal math, accrual vs cash view, duplicate-click guard, cash threshold, row lock plus ETag on edit and delete are right. No bug found. | clean |
| `routers/admin.py` users (list, create, update, salary history) | reviewed | A manager with `manage_staff` could set a salary when creating an account and change overtime multiplier or limit on update (salary on update was already owner-only; these fields change pay and the manager cannot even see them). | fixed: PR "Staff pay fields" (403 for non-owner). Tests: `tests/test_staff_pay_fields.py` |

Not changed on purpose (payroll data semantics, owner decision): a locked month's report is still recomputed live from current salary and attendance, and advance installments are not covered by the month lock.
