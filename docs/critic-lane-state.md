# Critic lane state

Adversarial review of PharmaCore, page by page, in risk order. Method: falsifiable hypothesis, failing repro or direct evidence, small fix PR, merge at 14/14 checks on a pinned head sha, comment on #745.

## Merged
- PR #873 (0f5eefa6): D2 wallet fee is charged on the wallet legs only (backend and POS screen). Also D1, which was WRONG and is reverted in #875.
- PR #875 (ca41bb38): reverts D1. A single card/instapay/wallet overpay made the drawer lose the change while the ledger booked nothing on cash. Drawer and ledger now agree again (no cash movement).
- PR #879 (53517f2c): D3 (P2). The ledger booked a whole split-tender sale (and its refund) to one account, the stored method of the sale. Each leg now lands on its own account. Found by the drawer-vs-ledger random differential probe.
- PR #881 (0c5c32a0): D4 (P2). Returns and refunds were only refused while out for delivery; a door order refunded or fully returned while assigned could still go out and be delivered, and a short collection added the whole bill to customer debt. start and deliver now return 409 delivery_sale_not_active.
- PR #883 (e265ff7d): D5 (P2, money). A door order part-returned before delivery still expected the full bill at the door, so exact collection of the rest was booked short and became debt. expected_cash nets returns made before delivery. Delivery differential probe clean on seeds 1-5 afterwards.

## Hypotheses disproven
- H3 invoice discount above the net subtotal: rejected with 400, clamp unreachable.
- H4 stocktake with loose_units: counts boxes, leaves loose tablets alone. No loss, no screen counts loose tablets. By design.
- H5 payroll pay_block with a falsy overtime multiplier: falls back to the day/night default. Divisor and multipliers are bounded.
- H6 wallet fee rounding frontend vs backend: 1.2M cases match ROUND_HALF_UP.
- H7 customer debt: 120 random steps (credit sales with down payments, cash/card debt payments, partial returns, full refunds). The statement always reconciles, debt never goes negative, ledger 1100 moves with debt.
- H8 settings leak: GET /api/settings is open to any signed-in user, but no secret keys are stored in system settings.

- H9 drawer vs ledger, random ops (cash, card, wallet, split, credit, debt payments, returns, refunds, cash-outs, 300 steps, 4 seeds): clean after #875 and #879.

## Open owner question
Should a single card/instapay/wallet tender above the bill be allowed (it prints a change amount, no cash moves)? Note: split sales also accept a non-cash overtender; an earlier claim that they reject it was wrong (probe payload error).

## Page coverage (30 pages)
Partly covered: POS, Shifts, Delivery (cash at door, refund and return interplay). Code read, no defect: Customers (payments, statement), PayrollRun, Settings, StockLedger/stocktake, Insurance (plan_claim).
Not started: BarcodeStudio, CatalogImport, ControlledRegister, Medicines, Dashboard, OwnerDigest, Finance, Ledger, Advances, Employees, Hours, Rota, Expirations, Inventory, Recalls, Transfers, Notifications, Branches, SecurityBackup, Suppliers, Reports.

## Queue
Delivery cash at door is covered by the delivery probe (clean). Extend the probe to transfers, insurance claims and settlements. Transfers between branches, Suppliers and purchase payments, Reports and exports totals vs ledger, Controlled register, Recalls, Expirations, Arabic receipt PDF, Licensing, Backup restore.

## Local test notes
Python 3.10 box, older fastapi and SQLAlchemy than the pins. test_db_availability needs psycopg2 and only runs in CI.
