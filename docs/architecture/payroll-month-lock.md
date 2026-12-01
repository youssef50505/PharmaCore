# Payroll month lock and payslips (design)

Status: snapshots built (migration 0022, Nov 30 2026): locking stores each employee's report row in `payroll_snapshots`; the report and payslips of a locked month read it (`locked: true`), `live=true` recomputes. Attendance corrections, leave changes and advance skips and new advances whose installments land in a locked month answer 409 `payroll_month_locked`. The rest of this page is the original proposal. Status then: proposal. The lock/snapshot part changes stored payroll data and waits for the owner's go-ahead. Payslips only read, and can ship first.

## Today
- The attendance report (`build_report`) recomputes pay on every call: `salary / 208 x hours`, overtime by the employee's limit and multiplier, then the owner's manual bonus (`payroll_bonuses`) and the advance deduction (`advance_installments`).
- Nothing stops a later change from moving a number that was already paid: an attendance correction, a bonus edit, a salary edit, an advance skip, a changed divisor.
- Net pay is not one number in the API: `total_pay` (before bonus), `bonus_amount`, `advance_deduction`, `pay_after_advances`.

## Net pay (one definition)
`net_pay = total_pay + bonus_amount - advance_deduction`. The report gets `net_pay` for the owner. `pay_after_advances` stays as is (no bonus) so nothing existing changes.

## Payslip (read only, ships first)
- `GET /api/payroll/payslips?month=` returns one A4 PDF with a page per employee (`user_id=` narrows it to one). Owner only. The route is `payslips` (plural); there is no singular `/api/payroll/payslip`.
- Arabic RTL by default (`lang=en` available). Contents: pharmacy name, month, employee name, role, schedule, days, hours, regular hours and pay, overtime hours and pay, bonus (with note), each advance installment as its own deduction line, late/early/absent counts, net pay, and two signature lines.
- Numbers come from the report for open months and from the frozen snapshot for locked months. A locked month shows "locked on <date> by <owner>".

## Lock (needs the owner's go-ahead)
New tables:
- `payroll_months(month unique, status locked|open, locked_by, locked_at, unlocked_by, unlocked_at, unlock_reason)`.
- `payroll_snapshots(month, user_id, data JSON, version, created_at)`: the full report row for each employee at lock time, including pay block, bonus, advance lines, rota comparison.

Rules:
1. Only the owner locks. Only a finished month can be locked (the current month is refused unless `force=true`, which is audited as a warning).
2. Locking is one transaction: write snapshots, then mark that month's advance installments paid (the existing settle logic), then audit `PAYROLL_MONTH_LOCKED`.
3. A locked month returns snapshot numbers from `/api/attendance/report` (`locked: true`). `?live=1` returns the recomputed numbers so the owner can see what would differ.
4. While locked, these return 409 `month_locked` for dates in that month: set bonus, attendance corrections, advance skip/cancel for that period, manual attendance edits. Salary and overtime edits still work but do not change the locked numbers.
5. Unlock is owner only, needs a written reason, is audited as a warning, and the next lock writes a new snapshot version. Old versions stay.
6. No cron, no auto-lock.

## Build order
1. This doc.
2. Payslip PDF per employee and all employees (read only, merges on local verification).
3. `net_pay` field in the report (read only).
4. Lock tables, snapshots, endpoints and 409 guards, plus a lock button on the payroll table. HOLD until the owner confirms.
5. Payslip and report read snapshots for locked months (after 4).

## Open questions for the owner
- Should locking also mark advance installments paid (proposed: yes, same transaction)?
- Allow locking the current month with `force`, or only finished months?
- Who prints payslips: owner only (proposed) or shift manager for their branch?
