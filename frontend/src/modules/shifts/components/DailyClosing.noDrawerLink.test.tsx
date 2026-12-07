import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { DailyClosing } from '@/modules/shifts/components/DailyClosing';

/**
 * #1990: "cash expenses outside any shift" was a figure with no way to its own rows. On the finance page, where the
 * expenses ledger lives, the figure now opens them; standing alone it stays text because there is nothing to open.
 */
const user = { id: 1, username: 'admin', full_name_en: 'U', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const CLOSING = {
  day: '2026-11-27', branch_id: null,
  sales: { invoices: 0, gross: 0, by_method: [] }, returns: { count: 0, total: 0, cash: 0 },
  expenses: { count: 1, total: 75, cash: 75, supplier_payments_total: 0, supplier_payments_cash: 0 },
  net_sales: 0, shifts: [],
  reconciliation: { closed_shifts: 0, open_shifts: 0, expected_cash: 0, counted_cash: 0, variance: 0,
    net_cash_recorded: -75, cash_sales_outside_shifts: 0, cash_expenses_outside_shifts: 75, balanced: true },
};
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'content-type': 'application/json' } });

function setup(props: any = {}) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(CLOSING));
    return Promise.resolve(json([]));
  }));
  render(<AppProvider><DailyClosing {...props} /></AppProvider>);
}

describe('DailyClosing outside-shift expenses link', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('opens the rows behind the figure for that day', async () => {
    const onShow = vi.fn();
    setup({ onShowOutsideShiftExpenses: onShow });
    expect(await screen.findByText(/مصروفات كاش خارج أي شيفت/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'اعرض المصروفات' }));
    expect(onShow).toHaveBeenCalledWith('2026-11-27');
  });

  it('stays a plain figure when the screen holding it has no ledger to open', async () => {
    setup();
    expect(await screen.findByText(/مصروفات كاش خارج أي شيفت/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'اعرض المصروفات' })).toBeNull();
  });
});
