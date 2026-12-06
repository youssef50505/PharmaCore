# Accounting rules

Decided in Nov 2026 by the main agent under the owner's grant of full access (owner message 9:32 on WhatsApp); the owner can overrule any rule.
One shared implementation:
`backend/app/accounting.py`.
Money is Decimal in EGP.

1. **Tax is not revenue.** Revenue, gross profit and net profit are net of sales tax. The tax collected is its own line (a liability owed to the tax authority). It works the same when `tax_rate` is 0 (tax is 0).
   Source: in Egypt the VAT a seller charges is output tax collected for the Egyptian Tax Authority, not the seller's income (Value Added Tax Law no. 67 of 2016, https://eta.gov.eg/sites/default/files/2024-02/Law-english-no.67-2016.pdf.pdf; summary https://eg.andersen.com/value-added-tax-in-egypt/).
2. **Net profit deducts payroll.** Recorded salary expenses are already in operating expenses.
   When the month has fewer recorded salaries than the active employees' base salaries, the shortfall is deducted as an **estimated payroll** line, labelled in the UI and exports with a warning, plus the figure `net_profit_before_estimated_payroll`.
   Nothing is silently left out.
   Stored payroll data is not changed.
3. **Refunds count on the refund day, as a negative.** The sale stays on its sale day.
   The refund day is the first `REFUND` stock movement of the sale; a refunded sale with no movement row counts as refunded on its sale day (it nets to zero).
   The refund also takes its cost of goods and its tax back out on that day.
   This is how a credit note works: it is booked on the date it is issued, not backdated to the invoice.
3b. **Partial returns and return invoices** (`sale_returns`) follow rule 3 per return: booked on the day of the return, with the returned share of the invoice tax and the cost of the returned items.
   A return refunds the item's share of what the customer paid (invoice discount and tax included); the returns of one invoice add up to exactly its total.
   An invoice with returns cannot be fully refunded any more; when every piece is back it shows as refunded.
4. The cash view (daily closing, finance `cash_net`) uses what was actually paid, tax included, and refunds on the day the money went back.
   A split-tender sale counts each leg on its own rail net of the change handed back (taken off cash), so the closing's gross and cash rows equal the invoice totals, never the cash tendered (shift figures use the same helper, `split_method_amounts`).
   For finance `cash_net` that means an invoice's total minus the customer's debt, the insurer's share and cash still with the driver; plus driver remittances, customer debt payments and company settlements (the same split as the ledger journal).
   Tested in test_finance_cash_net.

Where it applies: monthly P&L (`/api/reports/profit-loss`, PDF/Excel), Finance summary (`/api/finance/summary`).
Daily closing already used refund-day cash.
Also converted:
Analytics summary, daily series and period comparison, branch comparison, owner KPI (today / yesterday / week, payment split, trend) and the shop-wide dashboard cards and chart.
Sales there are gross (tax included) minus refunds on the refund day; an invoice refunded in full no longer counts as an invoice (a partial return does not). 

The counter-role (cashier, pharmacist, assistant) dashboard is net of refunds through `accounting.cashier_effects`, so a refund comes off the cashier who made the sale (test_my_sales_dashboard_net).

Ledger (`/api/ledger/*`, modules/finance/ledger.py): read-only double entry derived from sales, refunds (via sale_effects, so it agrees with the P&L and VAT report), goods received, supplier payments, supplier credit notes, customer debt payments and expenses.
Accounts: cash 1000 (cash payments and the down payment of a credit sale), bank and cards 1010 (every other method), cash with delivery drivers 1050 (pay-at-the-door invoices debit it instead of cash; a `delivery_remittances` row moves the amount to 1000 on the day it is handed over; what the customer did not hand over is debited to 1100 as his debt); a return of a door invoice credits 1050 for the part the driver still holds and never touches customer debt unless the order was delivered short, so returning a failed or cancelled order empties its custody, customer receivables 1100, insurance and company receivables 1110, inventory 1200, payables 2000, VAT payable 2100, sales 4000, returns 4900, cost of goods 5000, expenses 61xx-69xx.
The daily closing names the cash still with the drivers: pay-at-the-door orders delivered by the end of that day, minus what was handed into a drawer by then (`cash_with_drivers`); it is not drawer cash and is not in the day's recorded cash.
A credit sale debits 1100 for its unpaid part only (total minus `amount_paid`); a customer debt payment (`customer_payments`) credits 1100 against cash or bank by its method; a return or refund on a credit sale credits 1100 for the debt it cancels (`credit_debt_part`, debt first) and the rest goes back as cash.
`GET /api/ledger/reconciliation` compares 1100 with the sum of customer `debt_balance` (`receivables`).
The company's share of an insured sale (`sale_claims.company_share`) debits 1110 instead of cash or bank, a return credits 1110 for its `company_part` and the rest goes back as cash, and a company settlement (`claim_settlements`) debits cash or bank by its method and credits 1110.
A cash settlement can name the drawer it was paid into (`branch_id`, `shift_id`): that drawer's expected cash counts it, so the pharmacist's count matches and the close posts no overage.
Cash that goes to the safe names no drawer and stays out of every drawer count, and every settlement recorded before drawers were recorded is like that.
A branch-filtered journal posts the settlements that name that branch, so a branch's cash account matches its drawers; a settlement with no branch stays in the shop's books only.
Tested in test_claim_settlement_drawer.
Reconciliation compares 1110 with what the companies still owe on their claims (`insurance`).
A claim the company paid for and then took back leaves a credit on 1110, so a settlement collects only the net across that company's claims, never the gross of its open ones: money owed back to the company is never collected from it again.
Tested in test_insurance_reversal_credit.
Opening balances (cash, bank, receivables, insurance receivables, stock, payables) are entered once by the owner (`PUT /api/ledger/opening-balances`, new version per save, migration 0025); equity 3000 is assets minus payables on that day.
Payables and receivables can be itemised per supplier and per customer (`POST /api/ledger/opening-balances/parties`, migration 0059, first-day checklist step `opening_balances`): the amount is added to the party's own balance (`balance_due` / `debt_balance`) and to the 2000 / 1100 opening total in one new version, so the reconciliation matches from day one.
One row per party ever: posting the same amount again is skipped, a different amount is refused (409) and changed only by the audited correction (owner, reason required, warning in the audit log).
Once itemised, the aggregate `PUT` cannot overwrite those two totals.
Tested in test_opening_parties.
The balance sheet (`/api/ledger/balance-sheet`) is the opening balances plus every record since; equity is opening equity plus profit since, before any payroll estimate.
A closed shift's drawer variance posts on its closing day (`shift_variance`): a shortage (counted below expected) debits cash-drawer-shortage 6600 and credits cash 1000, an overage debits 1000 and credits cash-drawer-overage 4700; open shifts post nothing, and a branch-filtered journal sees only its own drawers.
A drawer counted at a handover posts the same way on the day it was taken (`handover_variance`), because the shift's expected cash restarts from that count and the shortage or overage never appears in the closing difference.
Tested in test_accounting_rules, test_ledger_opening_balance_sheet, test_shift_variance_ledger and test_handover_variance_ledger.

Drawer cash paths (`shift_figures`, `figures_by_person`, `/api/finance/daily-closing`): every way cash enters or leaves a drawer is counted the same way in all three.
Cash a company pays for its claims into a drawer, and cash a customer pays toward his debt, are drawer cash: the shift's expected cash counts them, the day's recorded cash counts them (`reconciliation.claim_settlements_cash` names the company part) and the per-person breakdown counts them against the person who took the money, so the persons' nets add up to the drawer.
A settlement that names no drawer (a transfer, a cheque, the safe, or a row from before drawers were recorded) is not drawer cash anywhere.
Tested in test_claim_settlement_drawer, test_daily_closing_settlement_cash, test_ledger_branch_claim_settlement and test_figures_by_person_drawer_cash.
Drawer corrections and the day's balance (`/api/finance/daily-closing`): a closed shift's figures are never rewritten, and the owner explains a short or over drawer with a signed correction on that shift (positive adds cash, negative removes it).
The daily closing counts the corrections recorded on the shifts it lists: it shows their count and net beside the raw variance, and the day balances only when every drawer was counted, nothing was recorded outside a shift, and the variance is fully explained by those corrections (`unexplained_variance` 0.00).
A partial correction leaves the rest unexplained.
Cash that no drawer counted is named on its own line and keeps the day unbalanced:
`cash_sales_outside_shifts`, `cash_expenses_outside_shifts` and `cash_supplier_payments_outside_shifts` (a supplier paid in cash with no drawer open, or while several were open so the row names none - a cash payment may be recorded without a drawer, and the day then says so instead of balancing).
Tested in test_daily_closing_corrections, test_untagged_cash_multi_drawer and test_daily_closing_supplier_cash.

Period close (`/api/ledger/periods`, migration 0026): the owner can close a finished month.
Expenses dated in a closed month cannot be added, edited (old or new date) or deleted (409 `period_closed`); the month's figures are kept in the close record.
A shift opened in a closed month cannot be reopened or get a correction (409 `period_closed`), so its counted cash and variance stay as the owner froze them.
Opening balances (shop wide, per party, and the per-party correction) cannot be saved on a date in a closed month or over an opening that sits in one (409 `period_closed`).
A purchase order received in a closed month cannot be cancelled, and the rest of a part-received order cannot be received after its first receipt day falls in a closed month (409 `period_closed`); the ledger books the whole order on its first receipt day.
Sales cannot be back-dated and supplier payments are dated when paid, so expenses are the records that can still land in an old month.
Reopening needs a reason and is audited.
Tested in test_period_close.

Payroll run (`/api/payroll/run`, migration 0027): pays a locked payroll month from the frozen snapshot (net pay = pay + bonus - advance installments).
Each employee gets one `salaries` expense dated the month's last day, so the P&L stops estimating that payroll and the ledger books it to 6100.
A payroll run books the whole gross pay, not only the net: Dr 6100 salaries for the gross, Cr the money account for the net, Cr 2200 insurance payable and 2210 income tax payable for what was withheld, Cr 1300 employee advances for the installment deducted from pay, so the expense is net + insurance + tax + advance and the sheet balances; the profit and loss reads the same gross in its salaries line, total expenses, category breakdown and branch rows, and ties to the ledger for the month (migration 0076, tested in test_payroll_books_ledger).
A payment made before migration 0076 carries nothing withheld and books the net only, exactly as it did, so a closed month keeps the figure it had.
A new advance posts its own money movement on its advance date (Dr 1300 employee advances, Cr 1000 cash or Cr 1010 bank, chosen on the advance form), the run's installment credits 1300 so it shows what the employee still owes, and an advance from before migration 0076 posts nothing and stays manual; a closed month refuses the advance and its cancellation with 409 `period_closed`, naming the month (tested in test_advance_ledger_booking).
One payment per employee and month; repeating the run pays only who is unpaid.
Refused (409) if the month is closed in the books.
Insurance and income tax deductions are not in the run: they need owner-set rates (issue filed).
Unpaid employees whose installments cover their whole pay (net <= 0) are listed in `no_pay_employees` / `no_pay_count` and the page names them; nothing is paid for them.
When the month is settled (`POST /api/advances/settle`), a locked month's frozen sheet caps what was really withheld: the employee's due installments are recovered only up to pay + bonus (a boundary installment is split: recovered part marked paid, original amount kept in the audit log) and the rest moves to the end of the schedule as a new due installment, like a skipped month, so unrecovered money never vanishes (owner option 1, issue #447; tested in test_advances).
A net pay of zero or less is shown as it is on the month's sheet and the payslip, with a line saying it is not paid and needs a manual settlement by the owner.
The payroll run never pays it, and nothing is carried into the next month automatically: the next month starts from its own pay, and any settlement is a manual entry by the owner.
Employee insurance and income tax come off the pay first, so the limit is pay + bonus - insurance - tax (tested in test_advance_settle_statutory).
Settling is only for a month whose payroll is final: a month with no payroll lock is refused (409 `advance_settle_month_not_locked`) instead of marking installments paid that payroll never withheld, which used to show the advance repaid while the employee kept the money; a month locked before snapshots existed still marks everything paid (tested in test_advances).
Employees a run has paid for a month are settled: the profit and loss and the finance page drop their base-salary estimate for the days that month covers, and the run's expense does not cover the estimate of employees still unpaid (a run pays hours worked, which can be far below the base salary; before, a fully paid month still showed the difference as estimated payroll).
An employee whose hire date is after the period has no estimate in it (the month before he was hired used to deduct his full salary).
Tested in test_payroll_run, test_payroll_run_no_pay and test_payroll_paid_estimate.
An absent day is priced on the sheet, not charged twice: the report prices the scheduled hours the employee did not work at his own hourly rate (`absence_hours`, `absence_pay`), and the payslip and the payroll Excel show it as its own line with the day count; the pay already leaves those hours out, so `net_pay` is never reduced by it a second time and an employee with no absence is priced at 0 (tested in test_absence_priced).
A monthly-salaried employee with no attendance rows in the month he leaves or the month he starts is paid pro rata from his salary (scheduled days employed / scheduled days in the month, weekly day off left out); the sheet says so ("Pay basis: Pro rata N of M days"), anyone with attendance rows keeps hourly pay, and the run pays him once from the locked snapshot (tested in test_payroll_pro_rata).
A fixed monthly allowance (بدل) lives on the employee (`users.allowance`, migration 0069, default 0): it is part of gross (pay = regular + overtime + allowance), never deducted, its own line on the payslip and the payroll Excel, and it travels in the payroll snapshot like every other pay field, so a month locked before the column existed keeps its own numbers and re-running it never adds an allowance to it; until a month is locked an allowance change applies to the whole month, the same rule as a salary change (tested in test_payroll_allowance).
The expense a run records for an employee is the ledger side of that payroll payment, so it cannot be edited or deleted from the expense screen (409 `payroll_expense_locked`); a wrong payroll is corrected with an adjustment expense, not by rewriting the run's posting (tested in test_payroll_expense_guard).
Cash flow (`/api/ledger/cash-flow`): the movement of cash 1000 and bank 1010 per kind of record, from the opening balances; the closing figure equals the balance sheet's cash and bank on the last day.
Tested in test_ledger_opening_balance_sheet.

Payables aging (`/api/purchases/payables-aging`): a supplier's balance due is bucketed by due date (receipt date + payment terms).
Money paid on account (no PO) settles the oldest open PO first, so what is still owed sits on the newest POs; a payment linked to a PO clears only that PO.
The receipt date is the day of the FIRST receipt, partial receipts included: payment terms run from the first delivery, a later partial receipt never moves it, and the ledger books "goods received" on that same date (a partly received order used to have no receipt date and aged and posted from its order date; old partly received orders that still have none age from the date of their first received batch).
Balance not allocatable to a received or partial PO (goods not received yet) is current, never overdue.
Inactive suppliers stay in the aging while they owe money (a PO ordered before deactivation can still be received), so aging, the overdue alert and the export agree with the ledger reconciliation, which sums every supplier.
Tested in test_payables_aging_fifo, test_purchases (test_16) and test_purchases_hunt (test_05) and test_suppliers_po_cases (test_41).

Supplier statement (`GET /api/suppliers/{id}/statement`): the statement shows what makes up the balance, not only three totals.
`opening_balance` is the party's first-day opening (the same amount the opening step added to `balance_due` and to 2000), `total_purchased` is the value of received and partly received orders, `total_paid` is every payment, and `other_adjustments` is whatever else moved the balance (a balance typed on the supplier card, a return credited back), computed as balance due minus (opening + purchased - paid).
So opening + purchased - paid + other always equals the balance due, and an owner never reads "purchased 0.00, paid 0.00, due 4,300.00" with nothing on the screen explaining the difference.
Tested in test_supplier_statement_opening.

Reconciliation (`/api/ledger/reconciliation`): ledger payables (2000) against the sum of supplier balances due.
A difference is shown, not hidden; it points at a record the ledger does not see.
A supplier credit note books its full amount against 2000, but the part not yet used against what we owe stays on the note and is not in the supplier's balance due, so it makes the difference negative;
`payables.unapplied_supplier_credit` names that part and `difference_without_unapplied_credit` is what is left unexplained (`matches` still compares the raw difference).
Tested in test_supplier_credit_balance.

Supplier payment methods are stored trimmed and lowercase (an empty one becomes bank_transfer), and a cash payment comes out of the drawer.
Payments already stored with another spelling are left as they are.
Tested in test_supplier_payment_method.

The shift manager's own dashboard is net of refunds made inside his shifts today (accounting.sale_effects per shift window), tested in test_my_shift_dashboard_net.

Payment terms: the number in a supplier's payment terms is capped at 3650 days, so a typo cannot break the payables aging page. Tested in test_payment_terms_cap.

Sales export (`/api/reports/export?report_type=sales`):
`Total` stays the invoice's gross total.
The added `Net of returns (EGP)` column is the invoice total minus every return recorded against it (any day), so its TOTAL row equals gross minus returns and reconciles with the P&L's net revenue once refunds fall in the same period.
Visible to every role that can export sales (profit stays owner-only).
Tested in test_sales_export_net.

Attendance boundaries: a schedule end of 24:00 is midnight (same as 00:00, the shift closes the next day); other times past 23:59 are rejected.
A forgotten check-out after the scheduled end (evening cover) is capped at 12 hours from the check-in, in the report, the list and the auto-checkout sweep alike, instead of being clamped back to the schedule end as 0 hours.
A forgotten check-out on a past day with the check-in before the schedule end is closed at the schedule end in the list, the hours screen, the rota comparison and the payroll report (`forgotten_checkout_end`); tested in test_unclosed_hours_agree.
Tested in test_attendance_report, test_attendance_night_cap and test_auto_checkout.
Statutory payroll deductions (issue 241): social insurance and income tax are deducted in the payroll sheet only from owner-entered settings (`payroll_insurance_employee_pct`, `payroll_insurance_employer_pct`, `payroll_insurance_floor`, `payroll_insurance_ceiling`, `payroll_tax_exempt_monthly`, `payroll_tax_brackets` as JSON monthly brackets, ascending, last open-ended); all default to 0/empty so nothing is deducted until the owner enters the current legal rates.
Insurance is charged on the gross (pay + bonus) clamped into the floor..ceiling band; income tax is progressive on gross - exempt - employee insurance.
The employer share is shown on the sheet for visibility and is not deducted from the employee; the books accrue it as the employer's own cost of the month (see below).
Withheld amounts are booked by the run's gross entry (2200 insurance payable, 2210 income tax payable), not tracked off-ledger (see the payroll books below).
The employer's own insurance share is a cost of the same month: the run accrues it as Dr 6150 employer insurance share, Cr 2220 employer insurance payable, from the employee's own `insurance_employer_pct` or, when he has none, the `payroll_insurance_employer_pct` setting; an employee with neither accrues nothing and is listed in the run status as missing, never estimated, and paying the authority has no route yet (issue 1319, tested in test_employer_insurance_accrual).
Paying the insurance and tax authority is its own record, never an Expense: it debits 2200 employee insurance withheld, then 2210 income tax withheld, then 2220 the employer share, for the amount actually remitted and never more than each still owes, and credits the drawer or the bank on the day the money moved, so the salaries line stays the gross and the payables clear (tested in test_statutory_settlement).
A remittance dated in a month the owner closed is refused with 409 `period_closed`, naming the month, and whatever is left stays on the sheet as payable.
An optional per-employee `insured_salary` (owner-only, on the staff record) replaces the gross as the insurance base when set - an explicit 0 opts the employee out of insurance; income tax always uses the real gross.
The employer share total for a locked month is surfaced in the payroll run status (`insurance_employer_total`) so the owner knows what is owed to the state.
Net pay = pay + bonus - advance installments - employee insurance - income tax, in the report, the payslip and the payroll run alike; snapshots frozen before these fields exist pay exactly like before.
Tested in test_statutory_deductions.

Input VAT on purchases (issue 242): a purchase order can carry the owner-entered VAT from the supplier invoice (`tax_amount`; unit costs are entered net of it, so the supplier is owed the received value plus the tax).
The first receipt adds the tax to the supplier balance, and on that same day the ledger books the goods received split - 1200 inventory at the received value, 2100 VAT as a debit, 2000 payables at the received value plus the tax.
The VAT report uses the same source and day rule, so the two always agree.
The VAT report gains `input_vat`, `input_vat_recorded` and `net_vat_payable` (net of input);
`net_tax_due` stays the output-only figure it always was.
Orders without a tax book exactly like before.
Tested in test_input_vat.
A debt the owner writes off books the loss to 6110 against the receivable 1100, once, from the expense row the write-off records - the write-off document is the reason for the entry, not a second one.
Stock that moves with no sale, purchase or supplier credit behind it - an adjustment in, an adjustment out, a stocktake variance - books against 6900 at the movement's own cost stamp, in both directions, so a month's stock variance is the net of them.
Every stock movement and where it lands in the books (issue #1516, so the next path added cannot go unbooked):

| Movement type | What it is | What the ledger books |
| --- | --- | --- |
| `purchase` | goods received from a supplier | 1200 debit at the received value, 2100 VAT as a debit, 2000 payables at the received value plus the tax |
| `sale` | stock sold | 5000 cost of goods debit, 1200 credit, on the sale day |
| `refund` | stock back from a customer | the sale's cost and its 1200 debit reversed, on the refund day |
| `return_supplier` | stock back to the supplier | the credit note debits 2000 and credits 1200 |
| `damage`, `disposal` | stock written off, with an Expense row | 6900 debit, 1200 credit, at the expense's amount |
| `adjustment_out` | stock taken off the shelf by hand | 6900 debit, 1200 credit, at the movement's cost stamp |
| `adjustment_in` | stock put on the shelf by hand | 1200 debit, 6900 credit, at the movement's cost stamp |
| `stocktake` | a counted variance | the session's net in the direction of the count, 6900 against 1200 |
| `transfer_out`, `transfer_in` | stock moved between branches | nothing: the two legs carry the same cost stamp and cancel shop wide, and whether 1200 follows stock between branches is #1494 |

Tested in test_stock_loss_ledger.
