import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { LedgerPage } from '@/modules/finance/pages/LedgerPage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['ledger'] } };
const TB = {
  date_from: '2026-11-01', date_to: '2026-11-30', branch_id: null, opening_balances_recorded: false,
  accounts: [
    { code: '1000', name_en: 'Cash', name_ar: 'الخزنة', type: 'asset', debit: 1150, credit: 0, balance: 1150 },
    { code: '4000', name_en: 'Sales', name_ar: 'المبيعات', type: 'income', debit: 0, credit: 1000, balance: -1000 },
    { code: '2100', name_en: 'VAT payable', name_ar: 'ضريبة القيمة المضافة المستحقة', type: 'liability', debit: 0, credit: 150, balance: -150 },
  ],
  total_debit: 1150, total_credit: 1150, balanced: true, net_income: 1000,
};
const JOURNAL = { entries: [{ date: '2026-11-02', source: 'sales', memo: 'Sales (cash) x3', lines: [{ account: '1000', debit: 1150, credit: 0 }, { account: '4000', debit: 0, credit: 1000 }, { account: '2100', debit: 0, credit: 150 }] }] };
const ACCOUNTS = [{ code: '1000', name_en: 'Cash', name_ar: 'الخزنة', type: 'asset' }, { code: '4000', name_en: 'Sales', name_ar: 'المبيعات', type: 'income' }];

const BS = { as_of: '2026-11-30', opening_balances_recorded: false, opening_as_of: null,
  assets: [{ code: '1000', name_en: 'Cash', name_ar: 'الخزنة', amount: 500 }], total_assets: 500,
  liabilities: [{ code: '2100', name_en: 'VAT payable', name_ar: 'ضريبة', amount: 100 }], total_liabilities: 100,
  equity: { opening_equity: 0, profit_since_opening: 400, total: 400 }, balanced: true };
let PERIODS: any[] = [{ month: '2026-10', closed_at: '2026-11-02T10:00:00', note: 'ok', summary: { revenue: 9000, net_income: 1200 } }];

function setup(tb: any = TB, journal: any = JOURNAL) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(tb ? 200 : 403, tb ?? { detail: 'no' }));
    if (url.includes('/api/ledger/cash-flow')) return Promise.resolve(json(200, { opening_known: false, opening: 0, lines: [{ source: 'sales', inflow: 1150, outflow: 0, net: 1150 }, { source: 'purchases', inflow: 0, outflow: 300, net: -300 }], net_change: 850, closing: 850 }));
    if (url.includes('/api/ledger/journal')) return Promise.resolve(json(200, journal));
    if (url.includes('/api/ledger/balance-sheet')) return Promise.resolve(json(200, BS));
    if (url.includes('/api/ledger/reconciliation')) return Promise.resolve(json(200, { payables: { ledger: 100, suppliers: 100, difference: 0, matches: true }, receivables: { ledger: 500, customers: 450, difference: 50, matches: false }, insurance: { ledger: 240, claims: 240, difference: 0, matches: true } }));
    if (url.includes('/api/ledger/opening-balances')) return Promise.resolve(json(200, { recorded: false }));
    if (url.includes('/api/ledger/periods')) return Promise.resolve(json(200, PERIODS));
    if (url.includes('/api/ledger/accounts')) return Promise.resolve(json(200, ACCOUNTS));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><LedgerPage /></AppProvider>);
  return calls;
}

describe('LedgerPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows the trial balance with totals, balanced flag, net income and the opening-balance note', async () => {
    setup();
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.getByText('Balanced')).toBeInTheDocument();
    expect(screen.getByText(/Opening balances are not recorded/)).toBeInTheDocument();
    expect(screen.getByText(/Net income/)).toBeInTheDocument();
  });

  it('says amounts are movement only when the opening balances are recorded but outside this view', async () => {
    setup({ ...TB, opening_balances_recorded: true, opening_included: false, opening_as_of: '2026-10-01' });
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.queryByText(/Opening balances are not recorded/)).toBeNull();
    expect(screen.getByText(/movement only/)).toBeInTheDocument();
  });

  it('shows no opening note when the opening balances are part of the view', async () => {
    setup({ ...TB, opening_balances_recorded: true, opening_included: true });
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.queryByText(/movement only/)).toBeNull();
    expect(screen.queryByText(/Opening balances are not recorded/)).toBeNull();
  });

  it('shows an empty state when the period has no entries', async () => {
    setup({ ...TB, accounts: [], total_debit: 0, total_credit: 0, net_income: 0 });
    expect(await screen.findByText('No entries in this period.')).toBeInTheDocument();
  });

  it('shows a retry block when the report cannot be loaded', async () => {
    setup(null);
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('lists journal entries with account names and the source label', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Journal' }));
    expect(await screen.findByText(/Sales \(cash\) x3/)).toBeInTheDocument();
    expect(calls.some((c) => c.includes('/api/ledger/journal?date_from='))).toBe(true);
    expect(screen.getByText(/1000 Cash/)).toBeInTheDocument();
  });

  it('shows the chart of accounts without date filters', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Chart of accounts' }));
    expect(await screen.findByText('4000')).toBeInTheDocument();
    expect(screen.queryByText('From')).not.toBeInTheDocument();
  });

  it('refuses a reversed date range without calling the server', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2000-01-01' } });
    expect(await screen.findByText('The start date is after the end date.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('shows the balance sheet with equity, a balanced flag and the no-opening note', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    expect(await screen.findByText('Total equity')).toBeInTheDocument();
    expect(screen.getByText(/No opening balances yet/)).toBeInTheDocument();
    expect(screen.getByText('Balanced')).toBeInTheDocument();
  });

  it('shows the ledger against supplier and customer records on the balance sheet', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    expect(await screen.findByText('Ledger against the records')).toBeInTheDocument();
    expect(screen.getAllByText('Matches').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Difference/)).toBeInTheDocument();
  });

  it('reconciles the insurers against the company share still owed on the claims', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    expect(await screen.findByText('Insurers owe')).toBeInTheDocument();
    expect(screen.getByText(/Records: .*240/)).toBeInTheDocument();
    expect(screen.getAllByText('Matches').length).toBe(2);
  });

  it('sends the insurance receivables opening balance with the other amounts', async () => {
    const puts: any[] = [];
    setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => { if (init?.method === 'PUT') { puts.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); } return inner(url, init); });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    fireEvent.change(await screen.findByLabelText('Owed by insurers and companies'), { target: { value: '180' } });
    fireEvent.submit(screen.getByLabelText('Owed by insurers and companies').closest('form')!);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ insurance_receivables: 180, receivables: 0 });
  });

  it('sends the receivables opening balance with the other amounts', async () => {
    const puts: any[] = [];
    const calls = setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => { if (init?.method === 'PUT') { puts.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); } return inner(url, init); });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    fireEvent.change(await screen.findByLabelText('Owed by customers'), { target: { value: '75' } });
    fireEvent.submit(screen.getByLabelText('Owed by customers').closest('form')!);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ receivables: 75, payables: 0 });
    expect(calls.length).toBeGreaterThan(0);
  });

  it('saves opening balances with a PUT and refuses a negative amount', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    const cash = await screen.findByLabelText('Cash in drawer and safe');
    fireEvent.change(cash, { target: { value: '-5' } });
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText('Amounts must be zero or more.')).toBeInTheDocument();
    fireEvent.change(cash, { target: { value: '250' } });
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText(/Opening balances saved/)).toBeInTheDocument();
    expect(calls.filter((c) => c.includes('/opening-balances')).length).toBeGreaterThan(1);
  });

  it('lists closed months and reopens one only with a reason', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Month close' }));
    expect(await screen.findByText('2026-10')).toBeInTheDocument();
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('  ');
    await userEvent.click(screen.getByRole('button', { name: 'Reopen' }));
    expect(await screen.findByText('Give a reason for reopening the month.')).toBeInTheDocument();
    prompt.mockRestore();
  });

  it('shows the cash-flow tab with inflow, outflow, net change and closing cash', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Cash flow' }));
    expect(await screen.findByText('Net change')).toBeInTheDocument();
    expect(screen.getByText('Closing cash and bank')).toBeInTheDocument();
    expect(screen.getByText(/opening cash starts from zero/)).toBeInTheDocument();
    expect(calls.some((u) => u.includes('/api/ledger/cash-flow?'))).toBe(true);
  });

  it('accepts Arabic-Indic digits and an Arabic decimal mark in the opening balances', async () => {
    const puts: any[] = [];
    setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => { if (init?.method === 'PUT') { puts.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); } return inner(url, init); });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    const cash = await screen.findByLabelText('Cash in drawer and safe');
    expect(cash).toHaveAttribute('type', 'text');
    fireEvent.change(cash, { target: { value: '\u0661\u0662\u0663\u066b\u0665' } });
    fireEvent.submit(cash.closest('form')!);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ cash: 123.5 });
  });

  it('refuses a non-numeric opening amount without calling the server', async () => {
    const puts: any[] = [];
    setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => { if (init?.method === 'PUT') { puts.push(1); } return inner(url, init); });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    const cash = await screen.findByLabelText('Cash in drawer and safe');
    fireEvent.change(cash, { target: { value: 'abc' } });
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText('Amounts must be zero or more.')).toBeInTheDocument();
    expect(puts).toHaveLength(0);
  });
});
