import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ProfitLoss } from '@/modules/finance/components/ProfitLoss';
import { json } from '@/test/helpers';

const user = (role: string) => ({
  id: 1, username: role, full_name_en: 'Owner', full_name_ar: 'المدير', role,
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
});
const PL = {
  month: '2026-11', invoices: 12, revenue: 10000, cogs: 6000, gross_profit: 4000, gross_margin_pct: 40,
  expenses: [{ category: 'rent', amount: 1000 }], total_expenses: 1000, net_profit: 3000, net_margin_pct: 30,
  info: { payroll_estimated: false, payroll_estimate_deducted: 0, net_profit_before_estimated_payroll: 3000, tax_collected: 1400, refunded_count: 0, refunds_total: 0 },
  previous: { month: '2026-10', revenue_change_pct: 5, gross_profit_change_pct: 4, net_profit_change_pct: 3 },
};

let calls: string[] = [];
const stub = (role: string) => {
  calls = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user(role)));
    if (url.includes('/api/reports/profit-loss')) return Promise.resolve(json(200, PL));
    return Promise.resolve(json(200, {}));
  }));
};

describe('ProfitLoss owner gate', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('shows the owner the profit and loss, including the older owner role', async () => {
    stub('owner');
    render(<AppProvider><ProfitLoss /></AppProvider>);
    expect(await screen.findByText('Monthly Profit & Loss')).toBeInTheDocument();
    expect(screen.getByText(/Net profit/)).toBeInTheDocument();
  });

  it('does not fetch or show it to a pharmacist', async () => {
    stub('pharmacist');
    render(<AppProvider><ProfitLoss /></AppProvider>);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText('Monthly Profit & Loss')).not.toBeInTheDocument();
    expect(calls.some((u) => u.includes('/api/reports/profit-loss'))).toBe(false);
  });
});
