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

  it('refuses to print a net figure when the base and the tax do not close (#2077 QC)', async () => {
    // the defect the QC measured: 28.00 of tax on a 100.00 base is 28% on a 14% sale
    setup({ vatBody: vat({ tax_rate: 14, taxable_sales: 100, tax_collected: 28, tax_refunded: 0, net_tax_due: 28,
      input_vat: 0, input_vat_recorded: true, net_vat_payable: 28, refund_gap: 0 }) });
    const warn = await screen.findByTestId('vat-warning-not-closed');
    expect(warn.textContent).toContain('غير مغلق');
    expect(warn.textContent).toContain(formatEGP(14, 'ar'));
    // the figure stays, and its state stands under it: a number is never hidden and never passes unmarked
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(28, 'ar'));
    expect(screen.getByTestId('vat-net-state').textContent).toContain('غير مغلق');
  });

  it('says when refunds are in none of the sales figures (#2077 QC)', async () => {
    setup({ vatBody: vat({ tax_rate: 14, refund_gap: 100 }) });
    const gap = await screen.findByTestId('vat-warning-refund-gap');
    expect(gap.textContent).toContain(formatEGP(100, 'ar'));
  });

  it('says the closing check did not run when the server sends no tax rate (#2210)', async () => {
    // the defect the QC measured - 28.00 of tax on a 100.00 base - and no rate from the server to check it with:
    // the screen cannot prove the return closes, so it must not let the figure stand as if it had been checked
    setup({ vatBody: vat({ taxable_sales: 100, tax_collected: 28, tax_refunded: 0, net_tax_due: 28,
      input_vat: 0, input_vat_recorded: true, net_vat_payable: 28 }) });
    expect(await screen.findByTestId('vat-check-rate-missing')).toBeInTheDocument();
    expect(screen.getByTestId('vat-checks-unrun').textContent).toContain('لم تُفحص');
    // the block forbids filing, and the figure prints with its state under it rather than passing as checked
    expect(screen.getByTestId('vat-checks-unrun-block').textContent).toContain('لا يُقدَّم قبل إجراء الفحوص');
    expect(screen.getByTestId('vat-net-payable').textContent).toContain(formatEGP(28, 'ar'));
    expect(screen.getByTestId('vat-net-state').textContent).toContain('غير متحقَّق');
    expect(screen.queryByTestId('vat-warning-not-closed')).toBeNull();
  });

  it('says the refund check did not run when the server sends no refund gap (#2210)', async () => {
    setup();
    expect(await screen.findByTestId('vat-check-refund-missing')).toBeInTheDocument();
    expect(screen.queryByTestId('vat-warning-refund-gap')).toBeNull();
  });

  it('runs both checks when the server sends both fields, and raises nothing on a return that closes (#2210)', async () => {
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

  it('never calls the VAT endpoint for a non-owner', async () => {
    const urls = setup({ role: 'pharmacist' });
    await new Promise((r) => setTimeout(r, 50));
    expect(urls.some((u) => u.includes('/api/reports/vat'))).toBe(false);
    expect(screen.queryByTestId('vat-return-panel')).toBeNull();
  });
});
