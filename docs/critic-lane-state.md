# Critic lane state

Adversarial review of PharmaCore, page by page, in risk order. Method: falsifiable hypothesis, failing repro or direct evidence, small fix PR, merge at 14/14 checks on a pinned head sha, comment on #745.

## Merged
- PR #873 (0f5eefa6): D2 wallet fee is charged on the wallet legs only (backend and POS screen). Also D1, which was WRONG and is reverted in #875.
- PR #875 (ca41bb38): reverts D1. A single card/instapay/wallet overpay made the drawer lose the change while the ledger booked nothing on cash. Drawer and ledger now agree again (no cash movement).
- PR #879 (53517f2c): D3 (P2). The ledger booked a whole split-tender sale (and its refund) to one account, the stored method of the sale. Each leg now lands on its own account. Found by the drawer-vs-ledger random differential probe.
- PR #881 (0c5c32a0): D4 (P2). Returns and refunds were only refused while out for delivery; a door order refunded or fully returned while assigned could still go out and be delivered, and a short collection added the whole bill to customer debt. start and deliver now return 409 delivery_sale_not_active.
- PR #883 (e265ff7d): D5 (P2, money). A door order part-returned before delivery still expected the full bill at the door, so exact collection of the rest was booked short and became debt. expected_cash nets returns made before delivery. Delivery differential probe clean on seeds 1-5 afterwards.
- PR #886 (D6, P1, money): my own regression from #879. An insured sale's company share (an 'insurance' payment leg) counted as a split, so the ledger moved it from cash to bank on top of the 1110 receivable. Ledger cash was short and bank over by the company share on every insured cash sale. Found by the insurance differential probe, clean on 4 seeds afterwards.
- PR #891 (2ca745b2): D7 (P3). The read-only license guard exempted all of /api/sessions/, so with a lapsed license a work session could still be corrected (rewrites attendance that payroll reads). Only heartbeat, lock and unlock stay exempt.
- PR #897 (8a31c168): D8 (P2, display only). A forgotten check-out on a past day showed 12h on the attendance list and hours screen but was paid 8h by the payroll report for a 09:00-17:00 employee. One helper, forgotten_checkout_end, now serves all three. Payroll numbers unchanged.
- PR #899 (0261001c): D9 (P2, money-adjacent). After a payroll run, the P&L report and finance page kept deducting the base-salary estimate for paid employees (salary 4,160, 8 hours, run paid 160, report still deducted 4,000). Paid employees are now settled, unpaid stay estimated (finance/payroll_paid.py).
- PR #901 (d1029297): D10 (P3, display only). The scheduled-vs-actual rota comparison showed 12h for a forgotten check-out where payroll, list and hours screen showed 8h. Same helper now (forgotten_checkout_end).
- PR #904 (6ce72a8f): D11 (P2, money-adjacent). Advance settle checked an installment only against pay + bonus, ignoring employee insurance and income tax. With insurance on, pay 160, installment 150, insurance 17.60: 150 marked recovered, only 142.40 was left, 7.60 vanished. Limit is now pay + bonus - insurance - tax, the rest carries on.
- PR #907 (f84dc32e): D12 (P3, money-adjacent). A month before an employee hire date still deducted his full salary as estimated payroll on the P&L report and finance page. Employees hired after the period are left out now.
- D15 (P2, money-adjacent). Cancelling a received purchase order with supplier VAT took the goods off the supplier balance but left the VAT: PO 100 + VAT 14 received (owes 114), cancelled, still owed 14 while the ledger (which skips cancelled orders) showed nothing. Cancel now takes the VAT back when the first receipt had added it. Found in the file-by-file pass (purchases_service.py). Test: test_po_cancel_input_vat.py.
- D16 (P3, display only). The supplier statement counted the ordered value of pending orders as Total Purchased, so Total Purchased minus Total Paid did not explain the Balance Due (a pending 60 order showed as purchased while owing nothing). It now counts received value plus invoice VAT, the same basis as the balance. Found in the file-by-file pass (suppliers_service.py). Test: test_supplier_statement_purchased.py. The supplier list field total_purchased is not shown anywhere and keeps the ordered basis.
- D17 (P2, money-adjacent). The finance summary by branch left on-account supplier payments out of the branch totals: a payment booked against the supplier, not against one order, never reached the branch it was paid from, so the branch figures did not add up to the supplier balance. It now filters on the payment's own branch and falls back to the purchase order's branch for older payments. Found in the file-by-file pass (finance_service.py). Test: test_finance_branch_supplier_payments.py.
- D18 (P2, money-adjacent, employee advances). After payroll for a month was locked and run, that month's installment had already been withheld from net pay (advance 100, pay 160, paid 60). Cancelling the advance then succeeded and left the installment due on a cancelled advance, so the withheld 100 was silently forgiven: the employee lost it and the books showed the advance closed. Cancel now answers 409 advance_unsettled_locked_month until that month is settled, which records what was recovered and carries the rest. Found in the file-by-file pass (api/advances.py). Test: test_advance_cancel_locked_month.py.
- D14 (P2, display only, money-adjacent). The purchases export showed ordered value minus paid as Remaining: pending and cancelled orders showed their full value as still owed, and a partly received order showed the ordered rather than the received value. The total row overstated what the pharmacy owes (cancelled 60 shown as 60 remaining). Remaining is now received value plus supplier VAT less paid, zero for pending and cancelled. Test: test_purchases_export_remaining.py.
- D13 (P3, only with PHARMACORE_LICENSE_MODE=enforce): a PC clock once set far ahead leaves the date guard on the later date, so a valid license showed a bare "expired" and a renewal was refused with no hint of the cause. The status and the install error now name the date the app saw and the remedy (fix the clock, delete .license_clock). Guard logic unchanged. Test: test_license_clock_hint.py.

## Hypotheses disproven
- H3 invoice discount above the net subtotal: rejected with 400, clamp unreachable.
- H4 stocktake with loose_units: counts boxes, leaves loose tablets alone. No loss, no screen counts loose tablets. By design.
- H5 payroll pay_block with a falsy overtime multiplier: falls back to the day/night default. Divisor and multipliers are bounded.
- H6 wallet fee rounding frontend vs backend: 1.2M cases match ROUND_HALF_UP.
- H7 customer debt: 120 random steps (credit sales with down payments, cash/card debt payments, partial returns, full refunds). The statement always reconciles, debt never goes negative, ledger 1100 moves with debt.
- H8 settings leak: GET /api/settings is open to any signed-in user, but no secret keys are stored in system settings.

- H10 transfers: ship, receive, cancel random run (300 steps, 3 seeds). Stock conserved across shelves and in transit, the movement log explains every box, nothing goes negative.
- H11 suppliers and purchases: 150 random steps x 4 seeds (POs with and without input VAT, partial receipts, cash and bank payments, returns to supplier). Drawer vs ledger cash, ledger 2000 vs supplier balance minus unapplied credit, ledger 1200 vs batch stock value all agree. A return bigger than the balance leaves unapplied credit by design.
- H12 profit and loss report vs ledger (4000/4900/5000): 120 random steps x 3 seeds (cash, card, credit, split, insured, returns, refunds), agree every step.
- H13 controlled register: 200 random steps x 3 seeds (captured sales, returns, refunds, transfers, receipts, supplier returns). Movement log sum equals batch stock per branch after every step, nothing negative.
- H14 FEFO, expiry and recall: 150 random steps x 3 seeds over batches that are expired, near, far and recalled. Sales take the exact FEFO allocation from eligible batches only, transfers never take from expired or recalled batches.
- H15 expenses: 150 random steps x 3 seeds (add, edit, delete, cash and non-cash). Drawer vs ledger cash and profit-and-loss expenses vs ledger 6xxx agree every step. Payroll run pays through the same expenses, so it is covered by this and by the code read.
- H16 VAT: 120 random steps x 3 seeds at a 14 percent rate (cash, card, credit, returns, refunds). The VAT report net tax equals ledger 2100, and tax collected equals the sum of invoice tax.
- H17 stocktake: a sale between the scan and the apply keeps its effect (the count applies the variance, not the counted absolute): 10 counted 7, 2 sold, apply gives 5.
- H18 frontend POS money math (posMath.ts computeTotals/splitLineDiscount) vs POST /api/sales: 400 random mixed box/strip/tablet carts with line and invoice discounts and tax 0/14, total_amount matched on all 400. Tax and per-row discount fields not compared.
- H19 profit-loss and VAT reports vs ledger trial balance (150 random cash sales with discount and tax 0/5/14, partial returns, refunds, expenses; seeds 1-3): P&L revenue = 4000 less 4900, cogs = 5000, net before payroll estimate = trial-balance net_income, VAT net_tax_due = account 2100, all to the cent.
- H20 sales export TOTAL "net of returns" = P&L revenue + net tax (150 random ops, seeds 1-3, to the cent). H21 low-stock alert count = medicines page low_stock_only count for medicines that have batches (14 medicines, random min stock, units, expiry, 60 random sales, 3 runs).
- H24 expired batches: disposing an expired batch moves the dashboard count, the expirations page, the expiry alert and expiry-by-branch together (2 to 1 batches, at-risk value 1064 to 238).
- H25 notification mute rules (code read plus existing tests in test_alert_rules.py): mute is per user, applied before the 120-row limit, read-all only touches what the user can see, payables and security stay hidden from non-owners. Clean. Read state is shared across users by design.
- H26 payables aging (code read plus test_payables_aging_fifo.py): buckets always sum to supplier balance (unallocatable remainder goes to current), partial-receipt terms run from first receipt, remaining balance is allocated newest-first. Clean.
- H27 e-invoice receipts against sales and returns: 120 sales at tax 0 and 14 with line and invoice discounts, plus 120 partial returns. Receipt totals matched the sales and the returns, and none were blocked. Clean.
- H28 insurance coverage percentage and per-invoice limit: the API rejects -50, 150 and -10 with 422, so the bounds hold. insurance_service.py read in full, clean.
- H22 Arabic PDF exports (sales, inventory, financial, low stock, suppliers): generated with lang=ar, text extracted shows shaped Arabic, inventory page rendered and inspected: right to left, headers and columns aligned, no clipped or reversed text. H23 dashboard and owner KPI vs finance page (100 random ops, 2 seeds, with returns and refunds): sales today equals revenue plus net tax, profit equals gross profit, invoice counts agree.
- H9 drawer vs ledger, random ops (cash, card, wallet, split, credit, debt payments, returns, refunds, cash-outs, 300 steps, 4 seeds): clean after #875 and #879.

## Open owner question
A CASH settlement from an insurer raises ledger cash (1000) but no drawer figure, because settlements are not tied to a shift. Should it enter the open drawer, or must it be banked (method bank)?

Should a single card/instapay/wallet tender above the bill be allowed (it prints a change amount, no cash moves)? Note: split sales also accept a non-cash overtender; an earlier claim that they reject it was wrong (probe payload error).

## Page coverage (30 pages)
Partly covered: POS, Shifts, Delivery (cash at door, refund and return interplay). Code read, no defect: Customers (payments, statement), PayrollRun, Settings, StockLedger/stocktake, Insurance (plan_claim).
Not started: BarcodeStudio, CatalogImport, ControlledRegister, Medicines, Dashboard, OwnerDigest, Finance, Ledger, Advances, Employees, Hours, Rota, Expirations, Inventory, Recalls, Transfers, Notifications, Branches, SecurityBackup, Suppliers, Reports.

## Queue
Delivery cash at door is covered by the delivery probe (clean). Probes done: delivery, transfers, insurance, suppliers, reports P&L and VAT, sales export, low-stock alerts, attendance hours, controlled register, FEFO and recalls. Next: PDF receipt in Arabic, rota coverage rules, advances installments vs payroll net, Licensing beyond the guard. Backup restore is skipped (heavily tested, durability audit rule).

## Local test notes
Python 3.10 box, older fastapi and SQLAlchemy than the pins. test_db_availability needs psycopg2 and only runs in CI.
