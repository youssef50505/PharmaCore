import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { DailyClosing } from '@/modules/shifts/components/DailyClosing';

// A drawer reopened after being counted short is shown as open again, not as a plain open drawer.
const user = { id: 1, username: 'admin', full_name_en: 'U', full_name_ar: 'م', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'content-type': 'application/json' } });
const row = (extra: any) => ({ id: 7, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', status: 'open', opened_at: '2026-11-27T09:00:00', closed_at: null,
  opened_by: { en: 'Owner', ar: 'المدير' }, closed_by: null, opening_cash: 100, expected_cash: 130, counted_cash: null, difference: null, reason: '', ...extra });

function setup(shift: any) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json({
      day: '2026-11-27', branch_id: null,
      sales: { invoices: 1, gross: 30, by_method: [{ method: 'cash', amount: 30 }] },
      returns: { count: 0, total: 0, cash: 0 },
      expenses: { count: 0, total: 0, cash: 0, supplier_payments_total: 0, supplier_payments_cash: 0 },
      net_sales: 30, shifts: [shift],
      reconciliation: { closed_shifts: 0, open_shifts: 1, reopened_open_count: 1, expected_cash: 0, counted_cash: 0, variance: 0, net_cash_recorded: 30, cash_sales_outside_shifts: 0, cash_expenses_outside_shifts: 0, balanced: false },
    }));
    return Promise.resolve(json([]));
  }));
  render(<AppProvider><DailyClosing /></AppProvider>);
}

describe('DailyClosing reopened drawer', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('says the drawer is open again, not simply open', async () => {
    setup(row({ reopened: true, reopened_at: '2026-11-27T17:30:00' }));
    expect(await screen.findByText(/open again/)).toBeInTheDocument();
  });

  it('a drawer that was never closed is still simply open', async () => {
    setup(row({}));
    expect(await screen.findByText(/- open$/)).toBeInTheDocument();
    expect(screen.queryByText(/open again/)).toBeNull();
  });
});
