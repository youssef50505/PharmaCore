import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { DashboardPage } from '@/modules/dashboard/pages/DashboardPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const KPI = {
  today: { revenue: 0, invoices: 0, avg_ticket: 0 }, yesterday: { revenue: 0, invoices: 0, avg_ticket: 0 }, last_week: { revenue: 0, invoices: 0, avg_ticket: 0 },
  vs_yesterday_pct: null, vs_last_week_pct: null, payment_split: { cash: 0, card: 0, other: 0, cash_pct: 0, card_pct: 0 },
  top_staff: [], trend: [], refunds: { today_count: 0, today_amount: 0, week_count: 0 }, shift_variance: { closed_shifts: 0, net_difference: 0, shifts_with_difference: 0, worst_difference: 0 },
};
const SUMMARY = { kpis: { transactions_today: 5, low_stock_count: 7, pending_orders: 3, total_medicines: 0, expired_batches_count: 2, near_expiry_batches_count: 4 }, shift_results: [], sales_chart: [], best_sellers: [], recent_transactions: [] };

const Gate: React.FC = () => { const { user } = useApp(); return user ? <DashboardPage /> : null; };

describe('Dashboard requests (performance)', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  });

  it('owner view loads the heavy summary once and shows its low stock count in the owner panel', async () => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    const f = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, KPI));
      if (url.includes('/api/dashboard/summary')) return Promise.resolve(json(200, SUMMARY));
      return Promise.resolve(json(200, []));
    });
    vi.stubGlobal('fetch', f);
    render(<AppProvider><Gate /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toBeInTheDocument(), { timeout: 5000 });
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toHaveTextContent('7'));
    const summaryCalls = f.mock.calls.filter((c) => String(c[0]).includes('/api/dashboard/summary'));
    expect(summaryCalls).toHaveLength(1);
    // the first-steps card still gets its medicine count: the page has 0 medicines in this fixture
    expect(screen.getByTestId('first-steps')).toBeInTheDocument();
  });
});
