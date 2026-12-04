import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { formatDate } from '@/shared/i18n/i18n';
import { json } from '@/test/helpers';

// The finance header cards are a cash-basis window (the API's /api/finance/summary date_from..date_to),
// while the P&L tab beside them is the accrual month. Without the period on the cards an owner compares
// two different "revenue" figures on one screen and reads it as a bug. The label must name the period.
const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };

const summary = {
  date_from: '2026-11-05',
  date_to: '2026-12-04',
  period_days: 30,
  pnl: { revenue: 72477.65, cogs: 51742.15, gross_profit: 20735.5, gross_margin_pct: 28.6, operating_expenses: 109667.5, net_profit: -88932, net_margin_pct: -122.7, supplier_debts: 152592.72, supplier_payments_out: 8000, cash_net: -45189.85, monthly_payroll_commitment: 76000, payroll_not_recorded: 0, net_profit_before_estimated_payroll: -88932 },
  payment_breakdown: {}, expense_breakdown: {}, branches: [], by_branch: [], daily: [], expenses: [],
};

function setup(lang: 'ar' | 'en') {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, summary));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><FinancePage /></AppProvider>);
}

describe('FinancePage header period label', () => {
  beforeEach(() => localStorage.clear());

  it('names the cash-basis period on the header cards in Arabic', async () => {
    setup('ar');
    const note = await screen.findByRole('note', { name: /أساس نقدي/ });
    await waitFor(() => expect(note.textContent).toContain(formatDate('2026-11-05', 'ar')));
    expect(note.textContent).toContain(formatDate('2026-12-04', 'ar'));
  });

  it('names the cash-basis period on the header cards in English', async () => {
    setup('en');
    const note = await screen.findByRole('note', { name: /cash basis/i });
    await waitFor(() => expect(note.textContent).toContain(formatDate('2026-11-05', 'en')));
    expect(note.textContent).toContain(formatDate('2026-12-04', 'en'));
  });
});
