# Accounting rules

Decided in Nov 2026 by the main agent under the owner's grant of full access (owner message 9:32 on WhatsApp); the owner can overrule any rule. One shared implementation: `backend/app/accounting.py`. Money is Decimal in EGP.

1. **Tax is not revenue.** Revenue, gross profit and net profit are net of sales tax. The tax collected is its own line (a liability owed to the tax authority). It works the same when `tax_rate` is 0 (tax is 0).
   Source: in Egypt the VAT a seller charges is output tax collected for the Egyptian Tax Authority, not the seller's income (Value Added Tax Law no. 67 of 2016, https://eta.gov.eg/sites/default/files/2024-02/Law-english-no.67-2016.pdf.pdf; summary https://eg.andersen.com/value-added-tax-in-egypt/).
2. **Net profit deducts payroll.** Recorded salary expenses are already in operating expenses. When the month has fewer recorded salaries than the active employees' base salaries, the shortfall is deducted as an **estimated payroll** line, labelled in the UI and exports with a warning, plus the figure `net_profit_before_estimated_payroll`. Nothing is silently left out. Stored payroll data is not changed.
3. **Refunds count on the refund day, as a negative.** The sale stays on its sale day. The refund day is the first `REFUND` stock movement of the sale; a refunded sale with no movement row counts as refunded on its sale day (it nets to zero). The refund also takes its cost of goods and its tax back out on that day. This is how a credit note works: it is booked on the date it is issued, not backdated to the invoice.
4. The cash view (daily closing, finance `cash_net`) uses what was actually paid, tax included, and refunds on the day the money went back.

Where it applies: monthly P&L (`/api/reports/profit-loss`, PDF/Excel), Finance summary (`/api/finance/summary`). Daily closing already used refund-day cash. Not yet converted (follow-up PR): Analytics charts and per-product / per-cashier views, dashboard totals; they still sum `total_amount` of completed sales.
