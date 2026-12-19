import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { VatReturnPanel } from '@/modules/reports/components/VatReturnPanel';
import { formatEGP } from '@/shared/i18n/i18n';
import { formatDate, formatMonth } from '@/shared/i18n/dateFormat';
import { localIsoMonth } from '@/shared/i18n/localDate';

const user = (role: string) => ({ id: 1, username: role, full_name_en: 'U', full_name_ar: 'م', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });

// the screen opens on the current month, so the fixture answers for it
const M = localIsoMonth();
const nextDay = (() => { const d = new Date(); d.setMonth(d.getMonth() + 1); return d; })();
const NEXT = `${nextDay.getFullYear()}-${String(nextDay.getMonth() + 1).padStart(2, '0')}`;

const vat = (over: Record<string, unknown> = {}) => ({
  month: M, date_from: `${M}-01`, date_to: `${M}-28`,
  taxable_sales: 15300.95, exempt_sales: 0, zero_rated_sales: 0, refunded_sales: 28,
  net_taxable_sales: 15300.95,
  tax_collected: 2142.13, tax_refunded: 3.92, net_tax_due: 2138.21,
  input_vat_recorded: true, input_vat: 300.1, net_vat_payable: 1838.11,
  days: [{ date: `${M}-03`, taxable_sales: 100.5, exempt_sales: 0, zero_rated_sales: 0, tax_collected: 14.07, tax_refunded: 0, net_tax: 14.07 }],
  ...over,
});

const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'content-type': 'application/json' } });

function setup(opts: { role?: string; vatBody?: any; periods?: any[]; purchased?: number | null } = {}) {
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    urls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(user(opts.role || 'admin')));
    if (url.includes('/api/reports/vat')) return Promise.resolve(json(opts.vatBody ?? vat()));
    if (url.includes('/api/ledger/periods')) return Promise.resolve(json(opts.periods ?? []));
    // `purchased: null` is the report answering with no total at all - an unread figure, not a zero
    if (url.includes('/api/reports/purchases-by-supplier')) {
      return Promise.resolve(json(opts.purchased === null ? { rows: [] } : { rows: [], totals: { purchased: opts.purchased ?? 0 } }));
    }
    return Promise.resolve(json([]));
  }));
  render(<AppProvider><VatReturnPanel /></AppProvider>);
  return urls;
}

describe('VatReturnPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('prints the figures the API returns, on their own lines', async () => {
    setup();
    expect(await screen.findByTestId('vat-print-sheet')).toBeInTheDocument();
    // the return shows the server's numbers unchanged: no arithmetic of its own on the screen
    expect(screen.getByTestId('vat-taxable-sales').textContent).toContain(formatEGP(15300.95, 'ar'));
    expect(screen.getByTestId('vat-tax-collected').textContent).toContain(formatEGP(2142.13, 'ar'));
    expect(screen.getByTestId('vat-input-vat').textContent).toContain(formatEGP(300.1, 'ar'));
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(1838.11, 'ar'));
    // and it says which month and which document it is
    expect(screen.getByTestId('vat-sheet-month').textContent).toContain(formatMonth(M, 'ar'));
    expect(screen.getByTestId('vat-sheet-reference').textContent).toMatch(/VAT-/);
    expect(screen.getByTestId('vat-sheet-printed').textContent).toContain(formatDate(new Date().toISOString(), 'ar'));
    // the base is already net of the returns: the paper says so, so the refund is not subtracted a second time
    expect(screen.getByTestId('vat-net-of-refunds').textContent).toContain('صافي بعد خصم المرتجعات');
    expect(screen.getByTestId('vat-net-of-refunds').textContent).toContain('ولا تُخصم مرة أخرى');
  });

  it('warns loudly when a month has taxable sales and no tax collected (#2076)', async () => {
    setup({ vatBody: vat({ taxable_sales: 15300.95, tax_collected: 0, net_tax_due: 0, input_vat_recorded: false, input_vat: null, net_vat_payable: null }) });
    const warn = await screen.findByTestId('vat-warning-tax-rate');
    expect(warn.textContent).toContain('نسبة الضريبة غير مضبوطة');
    expect(warn.textContent).toContain(formatEGP(15300.95, 'ar'));
    // the zero is never printed as a quiet, complete return
    expect(screen.getByTestId('vat-tax-collected').textContent).toContain(formatEGP(0, 'ar'));
  });

  it('does not warn about the tax rate when the month collected tax', async () => {
    setup();
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-warning-tax-rate')).toBeNull();
  });

  it('warns that input VAT is missing when stock was bought and none was recorded', async () => {
    setup({ vatBody: vat({ input_vat_recorded: false, input_vat: null, net_vat_payable: null }), purchased: 5000 });
    const warn = await screen.findByTestId('vat-warning-input');
    expect(warn.textContent).toContain('ضريبة مدخلات');
    // the box starts on the softer sentence and hardens once the month's purchases come back with a figure
    await waitFor(() => expect(screen.getByTestId('vat-warning-input').textContent).toContain(formatEGP(5000, 'ar')));
  });

  it('prints "not recorded" instead of 0.00 when the month\'s purchases were never entered (#2181)', async () => {
    // the server sends null, not zero: zero on a return that goes to the tax authority reads as "nothing to deduct"
    setup({ vatBody: vat({ input_vat_recorded: false, input_vat: null, net_vat_payable: null }), purchased: null });
    await screen.findByTestId('vat-print-sheet');
    const inputRow = screen.getByTestId('vat-input-vat');
    expect(inputRow.textContent).toContain('غير مسجل');
    expect(inputRow.textContent).not.toContain(formatEGP(0, 'ar'));
    expect(screen.getByTestId('vat-net-payable').textContent).toContain('غير مسجل');
  });

  it('prints a recorded zero as a zero, not as missing data (#2181)', async () => {
    // an order was received and its tax really was zero: the difference between "not entered" and "entered, zero"
    setup({ vatBody: vat({ input_vat_recorded: true, input_vat: 0, net_vat_payable: 28 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.getByTestId('vat-input-vat').textContent).toContain(formatEGP(0, 'ar'));
    expect(screen.queryByTestId('vat-not-recorded')).toBeNull();
  });

  it('prints a negative net as a refund, not as a minus sign', async () => {
    // input 220.50 - output 100.00 = -120.50: the pharmacy paid more tax than it collected, so the state owes it
    setup({ vatBody: vat({ tax_collected: 100, tax_refunded: 0, net_tax_due: 100, input_vat: 220.5, net_vat_payable: -120.5 }) });
    const row = await screen.findByTestId('vat-net-payable');
    expect(row.textContent).toContain('مسترد');
    expect(row.textContent).toContain(formatEGP(120.5, 'ar'));
    expect(row.textContent).not.toContain('-');
  });

  it('prints a positive net as payable, which is what the API means by a positive net', async () => {
    // output 2138.21 - input 300.10 = +1838.11: the pharmacy collected more than it paid, so it owes the state
    setup();
    const row = await screen.findByTestId('vat-net-payable');
    expect(row.textContent).toContain('صافي الضريبة المستحقة');
    expect(row.textContent).not.toContain('مسترد');
    expect(row.textContent).toContain(formatEGP(1838.11, 'ar'));
  });

  it('marks a closed month as closed and an open one as open', async () => {
    setup({ periods: [{ month: M, closed_at: '2026-12-01T10:00:00', note: '', summary: {} }] });
    expect(await screen.findByTestId('vat-month-closed')).toBeInTheDocument();
    expect(screen.getByTestId('vat-sheet-closed')).toBeInTheDocument();
  });

  it('opens on the current month and leaves a closed one behind for another month', async () => {
    setup({ periods: [{ month: NEXT, closed_at: '2026-12-01T10:00:00', note: '', summary: {} }] });
    expect(await screen.findByTestId('vat-month-open')).toBeInTheDocument();
    expect(screen.queryByTestId('vat-month-closed')).toBeNull();
  });

  it('checks that the tax printed is the tax of the base printed beside it (#2077 QC)', async () => {
    setup({ vatBody: vat({ tax_rate: 14, taxable_sales: 200, tax_collected: 28, tax_refunded: 0, net_tax_due: 28,
      input_vat: 0, input_vat_recorded: true, net_vat_payable: 28, refund_gap: 0 }) });
    expect(await screen.findByTestId('vat-print-sheet')).toBeInTheDocument();
    // 200.00 at 14% is the 28.00 of tax on the paper: the return closes and nothing is raised
    expect(screen.queryByTestId('vat-warning-not-closed')).toBeNull();
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(28, 'ar'));
  });

  it('refuses a return whose three lines do not add up (#2266)', async () => {
    // collected 28.00 less 3.92 given back is 24.08, and the paper prints 28.00 as the net
    setup({ vatBody: vat({ tax_rate: 14, taxable_sales: 100, tax_collected: 28, tax_refunded: 3.92, net_tax_due: 28,
      input_vat: 0, input_vat_recorded: true, net_vat_payable: 28, refund_gap: 0 }) });
    const warn = await screen.findByTestId('vat-warning-not-closed');
    expect(warn.textContent).toContain('غير مغلق');
    expect(warn.textContent).toContain(formatEGP(24.08, 'ar'));
    // the figure stays, and its state stands under it: a number is never hidden and never passes unmarked
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(28, 'ar'));
    expect(screen.getByTestId('vat-net-state').textContent).toContain('غير مغلق');
  });

  it('closes a month of twenty lines at 99.95 without any rate arithmetic (#2266)', async () => {
    // 1999.00 sold, 279.86 collected, nothing given back: the three lines agree, so the return closes
    setup({ vatBody: vat({ taxable_sales: 1999, tax_collected: 279.86, tax_refunded: 0, net_tax_due: 279.86,
      input_vat: 0, input_vat_recorded: true, net_vat_payable: 279.86, refund_gap: 0 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-warning-not-closed')).toBeNull();
    expect(screen.queryByTestId('vat-net-state')).toBeNull();
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(279.86, 'ar'));
  });

  it('closes the half-refunded month: 6.38 collected less 3.19 given back is the 3.19 net (#2267)', async () => {
    // 45.60 gross, 22.80 returned, 22.80 taxable; 14% of the 22.80 that stayed is 3.19
    setup({ vatBody: vat({ taxable_sales: 22.8, refunded_sales: 22.8, tax_collected: 6.38, tax_refunded: 3.19,
      net_tax_due: 3.19, input_vat: 0, input_vat_recorded: true, net_vat_payable: 3.19, refund_gap: 0 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-warning-not-closed')).toBeNull();
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(3.19, 'ar'));
  });

  it('names every rate on a month that sold at more than one (#2160)', async () => {
    setup({ vatBody: vat({ tax_rate: null, tax_rate_reason: 'multiple_rates', tax_rates_seen: [5, 14], refund_gap: 0 }) });
    const line = await screen.findByTestId('vat-rates-seen');
    expect(line.textContent).toContain('أكثر من نسبة ضريبة');
    expect(line.textContent).toContain('5');
    expect(line.textContent).toContain('14');
    // the figures still print: the line says what they are the sum of
    expect(screen.getByTestId('vat-print-sheet')).toBeInTheDocument();
  });

  it('prints the net of the lines that carry no rate, not just their count (#2160)', async () => {
    // 63 of 64 lines with no stored rate: the base is 15,956.70 and only 200.00 of it was ever given a rate
    setup({ vatBody: vat({ tax_rate: null, tax_rate_reason: 'rate_not_stored', tax_rates_seen: [14],
      lines_without_rate: 63, lines_without_rate_net: 15756.7, refund_gap: 0 }) });
    const line = await screen.findByTestId('vat-lines-without-rate');
    expect(line.textContent).toContain('٦٣');
    expect(line.textContent).toContain(formatEGP(15756.7, 'ar'));
  });

  it('prints no such line on a month whose lines all carry a rate (#2160)', async () => {
    setup({ vatBody: vat({ tax_rate: 14, tax_rate_reason: 'single_rate', tax_rates_seen: [14],
      lines_without_rate: 0, lines_without_rate_net: 0, refund_gap: 0 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-lines-without-rate')).toBeNull();
  });

  it('says when refunds are in none of the sales figures (#2077 QC)', async () => {
    setup({ vatBody: vat({ tax_rate: 14, refund_gap: 100 }) });
    const gap = await screen.findByTestId('vat-warning-refund-gap');
    expect(gap.textContent).toContain(formatEGP(100, 'ar'));
  });

  it('closes on its three lines even when the server sends no rate at all (#2266)', async () => {
    // the rate is not part of the check any more: collected 28.00 less nothing is 28.00, so the paper closes
    setup({ vatBody: vat({ taxable_sales: 100, tax_collected: 28, tax_refunded: 0, net_tax_due: 28,
      input_vat: 0, input_vat_recorded: true, net_vat_payable: 28, refund_gap: 0 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-warning-not-closed')).toBeNull();
    expect(screen.queryByTestId('vat-net-state')).toBeNull();
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(28, 'ar'));
  });

  it('says the refund check did not run when the server sends no refund gap (#2210)', async () => {
    setup();
    expect(await screen.findByTestId('vat-check-refund-missing')).toBeInTheDocument();
    expect(screen.queryByTestId('vat-warning-refund-gap')).toBeNull();
  });

  it('raises nothing on a return that closes and carries its refund gap (#2210)', async () => {
    setup({ vatBody: vat({ tax_rate: 14, refund_gap: 0, taxable_sales: 200, tax_collected: 28, tax_refunded: 0,
      net_tax_due: 28, input_vat: 0, input_vat_recorded: true, net_vat_payable: 28 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-checks-unrun')).toBeNull();
    // both checks ran and passed: the figure prints alone, with no state word beside it
    expect(screen.queryByTestId('vat-net-state')).toBeNull();
  });

  it('treats a close row with no date as not closed (#2210)', async () => {
    // a close that stopped half way leaves a row behind: the month is not closed and the paper may not say it is
    setup({ periods: [{ month: M, closed_at: null, note: '', summary: {} }] });
    expect(await screen.findByTestId('vat-month-close-undated')).toBeInTheDocument();
    expect(screen.queryByTestId('vat-month-closed')).toBeNull();
    expect(screen.queryByTestId('vat-month-open')).toBeNull();
    expect(screen.queryByTestId('vat-sheet-closed')).toBeNull();
    expect(screen.getByTestId('vat-sheet-close-undated')).toBeInTheDocument();
  });

  it('keeps the input VAT warning when the purchases report sends no total', async () => {
    // an unread total is "not known", not "nothing was bought": a fabricated zero would silence the warning
    setup({ vatBody: vat({ input_vat_recorded: false, input_vat: 0, net_vat_payable: 2138.21 }), purchased: null });
    expect(await screen.findByTestId('vat-warning-input')).toBeInTheDocument();
  });

  it('prints the taxable base in three lines, so the returns are not subtracted twice (#2267)', async () => {
    // 15,328.95 gross, 28.00 returned, 15,300.95 net: the two figures the server sent add up on the paper
    setup({ vatBody: vat({ gross_taxable_sales: 15328.95, taxable_sales: 15300.95, refunded_sales: 28, refund_gap: 0 }) });
    const gross = await screen.findByTestId('vat-gross-taxable-sales');
    const back = screen.getByTestId('vat-refunded-sales');
    const net = screen.getByTestId('vat-taxable-sales');
    expect(gross.textContent).toContain(formatEGP(15328.95, 'ar'));
    expect(back.textContent).toContain(formatEGP(-28, 'ar'));
    expect(net.textContent).toContain(formatEGP(15300.95, 'ar'));
    expect(gross.textContent).toContain('إجمالي');
    expect(net.textContent).toContain('صافي');
  });

  it('withholds the gross figure when the server sends one that does not add up (#2267)', async () => {
    // 15,300.00 is neither the net nor the net plus the returns: printing it would put three lines on the paper that
    // do not add up, so the sheet drops back to the two it can stand behind
    setup({ vatBody: vat({ gross_taxable_sales: 15300, taxable_sales: 15300.95, refunded_sales: 28, refund_gap: 0 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-gross-taxable-sales')).toBeNull();
    expect(screen.getByTestId('vat-taxable-sales').textContent).toContain(formatEGP(15300.95, 'ar'));
  });

  it('says the purchases were recorded without tax, and does not blame credit notes (#2281)', async () => {
    // a purchase order received with tax_amount 0 and no credit note at all: the old sheet called this "taken back in
    // full by supplier credit notes", a reason that never happened, on a paper that goes to the tax authority
    setup({ vatBody: vat({ input_vat: 0, input_vat_recorded: true, input_vat_zero_reason: 'no_tax_entered',
      supplier_credit_notes: 0, net_vat_payable: 19 }) });
    const line = await screen.findByTestId('vat-input-no-tax');
    expect(line.textContent).toContain('بلا ضريبة مدخلات');
    expect(screen.queryByTestId('vat-input-wiped')).toBeNull();
    expect(screen.getByTestId('vat-input-vat').textContent).toContain(formatEGP(0, 'ar'));
  });

  it('states no final payable when the input VAT was never recorded (#2281)', async () => {
    // a month with a sale and no purchase recorded: the paper says "not recorded" for the input VAT, so it may not
    // print a net payable either - saying "not known" and "28.00" in the same breath is the worst of both
    setup({ vatBody: vat({ input_vat: null, input_vat_recorded: false, input_vat_zero_reason: 'not_recorded',
      supplier_credit_notes: 0, tax_collected: 28, tax_refunded: 0, net_tax_due: 28, net_vat_payable: null }) });
    const net = await screen.findByTestId('vat-net-payable');
    expect(net.textContent).toContain('غير مسجل');
    expect(net.textContent).not.toContain(formatEGP(28, 'ar'));
    expect(screen.queryByTestId('vat-net-state')).toBeNull();
  });

  it('names the credit notes only when they exist, and counts them (#2281)', async () => {
    setup({ vatBody: vat({ input_vat: 0, input_vat_recorded: true, input_vat_zero_reason: 'wiped_by_credit_notes',
      supplier_credit_notes: 2, net_vat_payable: 19 }) });
    const line = await screen.findByTestId('vat-input-wiped');
    expect(line.textContent).toContain('إشعار خصم');
    expect(line.textContent).toContain('٢');
    expect(screen.queryByTestId('vat-input-no-tax')).toBeNull();
  });

  it('prints a dash, not a zero, when no purchase was recorded at all (#2281)', async () => {
    setup({ vatBody: vat({ input_vat: null, input_vat_recorded: false, input_vat_zero_reason: 'not_recorded',
      supplier_credit_notes: 0, net_vat_payable: 19 }), purchased: 500 });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.getByTestId('vat-input-vat').textContent).toContain('غير مسجل');
    expect(screen.getByTestId('vat-input-vat').textContent).not.toContain(formatEGP(0, 'ar'));
    // and it stays a gap worth warning about, because stock was bought
    expect(screen.getByTestId('vat-warning-input')).toBeInTheDocument();
    expect(screen.queryByTestId('vat-input-wiped')).toBeNull();
  });

  it('prints "not recorded" instead of 0.00 when the month\'s purchases were never entered (#2181)', async () => {
    // the server sends null, not zero: zero on a return that goes to the tax authority reads as "nothing to deduct"
    setup({ vatBody: vat({ input_vat_recorded: false, input_vat: null, net_vat_payable: null }), purchased: null });
    await screen.findByTestId('vat-print-sheet');
    const inputRow = screen.getByTestId('vat-input-vat');
    expect(inputRow.textContent).toContain('غير مسجل');
    expect(inputRow.textContent).not.toContain(formatEGP(0, 'ar'));
    expect(screen.getByTestId('vat-net-payable').textContent).toContain('غير مسجل');
  });

  it('prints a recorded zero as a zero, not as missing data (#2181)', async () => {
    // an order was received and its tax really was zero: the difference between "not entered" and "entered, zero"
    setup({ vatBody: vat({ input_vat_recorded: true, input_vat: 0, net_vat_payable: 28 }) });
    await screen.findByTestId('vat-print-sheet');
    expect(screen.getByTestId('vat-input-vat').textContent).toContain(formatEGP(0, 'ar'));
    expect(screen.queryByTestId('vat-not-recorded')).toBeNull();
  });

  it('never calls the VAT endpoint for a non-owner', async () => {
    const urls = setup({ role: 'pharmacist' });
    await new Promise((r) => setTimeout(r, 50));
    expect(urls.some((u) => u.includes('/api/reports/vat'))).toBe(false);
    expect(screen.queryByTestId('vat-return-panel')).toBeNull();
  });
});

// A closed month carries what the close froze beside today's figure, and names every figure it cannot compare (#1889).
const closedBlock = (over: Record<string, unknown> = {}) => ({
  month: M,
  closed_on: `${M}-30`,
  figures: [
    { key: 'output_vat', frozen: 2138.21, today: 2191.21, difference: 53, comparable: true, reason: null },
    { key: 'input_vat', frozen: null, today: 96, difference: null, comparable: false, reason: 'not_frozen_at_close' },
    { key: 'net_vat_payable', frozen: null, today: 2042.21, difference: null, comparable: false, reason: 'not_frozen_at_close' },
  ],
  ...over,
});

describe('VatReturnPanel closed-month comparison (#1889)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('prints the frozen output VAT beside today\'s figure and the difference', async () => {
    setup({ vatBody: vat({ closed: closedBlock() }), periods: [{ month: M, closed_at: `${M}-30T10:00:00` }] });
    const row = await screen.findByTestId('vat-closed-output_vat');
    expect(row.textContent).toContain(formatEGP(2138.21, 'ar'));
    expect(row.textContent).toContain(formatEGP(2191.21, 'ar'));
    expect(row.textContent).toContain(formatEGP(53, 'ar'));
  });

  it('says input VAT was not frozen at close, in Arabic, and prints no difference for it', async () => {
    setup({ vatBody: vat({ closed: closedBlock() }), periods: [{ month: M, closed_at: `${M}-30T10:00:00` }] });
    const row = await screen.findByTestId('vat-closed-input_vat');
    expect(row.textContent).toContain('مش مجمّد وقت الإقفال، مينفعش نقارنه');
    // no difference line at all: a 0.00 here would say "checked, nothing moved", which is not what happened
    expect(row.textContent).not.toContain('الفرق');
    expect(row.textContent).not.toContain(formatEGP(0, 'ar'));
    // today's own figure is still readable, so the sheet says less rather than nothing
    expect(row.textContent).toContain(formatEGP(96, 'ar'));
  });

  it('says the same in English', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    setup({ vatBody: vat({ closed: closedBlock() }), periods: [{ month: M, closed_at: `${M}-30T10:00:00` }] });
    const row = await screen.findByTestId('vat-closed-input_vat');
    expect(row.textContent).toContain('Not frozen at close, cannot be compared');
    expect(row.textContent).not.toContain('difference');
  });

  it('does not compare a branch view to a shop-wide close', async () => {
    setup({
      vatBody: vat({ closed: closedBlock({ figures: [{ key: 'output_vat', frozen: 2138.21, today: 2138.21, difference: null, comparable: false, reason: 'branch_view' }] }) }),
      periods: [{ month: M, closed_at: `${M}-30T10:00:00` }],
    });
    const row = await screen.findByTestId('vat-closed-output_vat');
    expect(row.textContent).toContain('الإقفال على مستوى الصيدلية كلها، فمينفعش نقارن بيه أرقام فرع');
  });

  it('shows no closed block on a month that is not closed', async () => {
    setup();
    await screen.findByTestId('vat-print-sheet');
    expect(screen.queryByTestId('vat-closed-compare')).toBeNull();
  });
});
