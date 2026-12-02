# Critic lane state

Adversarial review of PharmaCore, page by page, in risk order. Method: falsifiable hypothesis, failing repro or direct evidence, small fix PR, merge at 14/14 checks on a pinned head sha, comment on #745.

## Merged
- PR #873 (0f5eefa6): D1 change on non-cash overpay now comes off drawer expected cash (shifts, daily closing). D2 wallet fee is charged on the wallet legs only (backend and POS screen). Two tests that tendered 100000 on non-cash rails now tender the exact amount.

## Hypotheses disproven
- H3 invoice discount above the net subtotal: rejected with 400, clamp unreachable.
- H4 stocktake with loose_units: counts boxes, leaves loose tablets alone. No loss, no screen counts loose tablets. By design.
- H5 payroll pay_block with a falsy overtime multiplier: falls back to the day/night default. Divisor and multipliers are bounded.
- H6 wallet fee rounding frontend vs backend: 1.2M cases match ROUND_HALF_UP.
- H7 customer debt: 120 random steps (credit sales with down payments, cash/card debt payments, partial returns, full refunds). The statement always reconciles, debt never goes negative, ledger 1100 moves with debt.
- H8 settings leak: GET /api/settings is open to any signed-in user, but no secret keys are stored in system settings.

## Page coverage (30 pages)
Partly covered: POS, Shifts. Code read, no defect: Customers (payments, statement), PayrollRun, Settings, StockLedger/stocktake, Insurance (plan_claim).
Not started: BarcodeStudio, CatalogImport, ControlledRegister, Medicines, Dashboard, OwnerDigest, Delivery, Finance, Ledger, Advances, Employees, Hours, Rota, Expirations, Inventory, Recalls, Transfers, Notifications, Branches, SecurityBackup, Suppliers, Reports.

## Queue
Delivery cash at door and shortfall, Transfers between branches, Suppliers and purchase payments, Reports and exports totals vs ledger, Controlled register, Recalls, Expirations, Arabic receipt PDF, Licensing, Backup restore.

## Local test notes
Python 3.10 box, older fastapi and SQLAlchemy than the pins. test_db_availability needs psycopg2 and only runs in CI.
