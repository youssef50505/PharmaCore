import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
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

function setup(tb: any = TB, journal: any = JOURNAL) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(tb ? 200 : 403, tb ?? { detail: 'no' }));
    if (url.includes('/api/ledger/journal')) return Promise.resolve(json(200, journal));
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
});
