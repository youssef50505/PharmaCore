import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

/**
 * #1990: the closing screen says "cash expenses outside any shift: 50.00" and stops there. The finance page holds
 * both the figure and the ledger, so the figure opens the rows it counted: that day, cash, no drawer.
 */
const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };
const CLOSING = {
  day: '2026-11-27', branch_id: null,
  sales: { invoices: 0, gross: 0, by_method: [] }, returns: { count: 0, total: 0, cash: 0 },
  expenses: { count: 1, total: 50, cash: 50, supplier_payments_total: 0, supplier_payments_cash: 0 },
  net_sales: 0, shifts: [],
  reconciliation: { closed_shifts: 0, open_shifts: 0, expected_cash: 0, counted_cash: 0, variance: 0,
    net_cash_recorded: -50, cash_sales_outside_shifts: 0, cash_expenses_outside_shifts: 50, balanced: true },
};
const EXPENSES = [
  { id: 1, branch_id: 1, branch_name_en: 'Main', category: 'other', description: 'بوفيه', amount: 50,
    payment_method: 'cash', expense_date: '2026-11-27', reference_no: null, shift_id: null, etag: 'a' },
  { id: 2, branch_id: 1, branch_name_en: 'Main', category: 'other', description: 'كهرباء', amount: 80,
    payment_method: 'cash', expense_date: '2026-11-27', reference_no: null, shift_id: 7, etag: 'b' },
  { id: 3, branch_id: 1, branch_name_en: 'Main', category: 'other', description: 'إيجار المقر', amount: 30,
    payment_method: 'bank', expense_date: '2026-11-27', reference_no: null, shift_id: null, etag: 'c' },
];

function setup() {
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    urls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(200, CLOSING));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, branches: [], expenses: EXPENSES }));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return urls;
}

describe('FinancePage outside-shift expenses', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('opens the ledger on that day, cash, no drawer - the rows the figure counted', async () => {
    const urls = setup();
    fireEvent.click(await screen.findByRole('button', { name: 'اعرض المصروفات' }));
    // the list is the same day the closing was showing
    await waitFor(() => expect(urls.some((u) => u.includes('/api/finance/summary') && u.includes('date_from=2026-11-27'))).toBe(true));
    expect(await screen.findByText('بوفيه')).toBeInTheDocument();
    expect(screen.queryByText('كهرباء')).toBeNull();          // cash, but a drawer took it
    expect(screen.queryByText('إيجار المقر')).toBeNull();      // no drawer, but not cash
    expect(screen.getByRole('button', { name: /كاش بدون درج/ })).toBeInTheDocument();
  });

  it('the filter chip clears the filter and the day it came with', async () => {
    setup();
    fireEvent.click(await screen.findByRole('button', { name: 'اعرض المصروفات' }));
    fireEvent.click(await screen.findByRole('button', { name: /كاش بدون درج/ }));
    expect(await screen.findByText('كهرباء')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /كاش بدون درج/ })).toBeNull();
  });
});
