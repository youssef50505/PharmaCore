# Data-integrity check

A read-only scan of owner-side data. It counts and lists ids. It never changes, deletes or repairs a row:
you decide what to do with each finding.

* API (owner only): `GET /api/admin/data-integrity`
* Command line (uses `DATABASE_URL`): `cd backend && python scripts/check_integrity.py [--json]`
  Exit code 1 when any `error` finding exists, so it can run from cron.

Each check has a severity. **error** = the data is inconsistent. **warning** = may be legitimate, worth a look.

| Group | Checks |
| --- | --- |
| Staff | active staff on a deactivated branch (warning), staff on a branch that does not exist, negative salary, salary history of a missing employee |
| Shifts | closed before opened, closed without a closing time, open with a closing time, opened in the future, open more than 24 hours (warning), two open shifts in one branch, negative opening or counted cash, members or cash-out requests of a missing shift |
| Advances | installments do not add up to the amount, installment count differs from the record, no installments, zero or negative amount, missing employee, installments of a missing advance, settled advance with due installments |
| Money | expenses with zero or negative amount or a missing branch, bonuses of a missing employee or negative, customers with negative debt, suppliers with negative balance due (warning) |
| Time | leaves ending before they start or of a missing employee/branch, attendance with check-out before check-in, work sessions ended before started, sessions open more than 3 days (warning) |
| Stock | batches with negative quantity, batches of a missing medicine or branch |

Notes
* The database already blocks some of these (foreign keys and the non-negative stock check on newer databases), so on a healthy install most checks report 0. They are there for old databases, manual SQL edits and restores.
* Sample ids are the first 10 per finding; use them to open the row in the app or in SQL.
* It reads every table once per check (limit 5000 ids per check); on a very large database run it off hours.
* Payroll stored data is only read here; nothing about payroll is changed.
