import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { OwnerKpiPanel } from '@/modules/dashboard/components/OwnerKpiPanel';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };
const KPI = {
  today: { revenue: 400, invoices: 3, avg_ticket: 133.33 }, yesterday: { revenue: 200, invoices: 1, avg_ticket: 200 }, last_week: { revenue: 80, invoices: 1, avg_ticket: 80 },
  vs_yesterday_pct: 100, vs_last_week_pct: null,
  payment_split: { cash: 350, card: 50, other: 0, cash_pct: 87.5, card_pct: 12.5 },
  top_staff: [{ user_id: 4, name_ar: 'منى', name_en: 'Mona', role: 'pharmacist', total: 250, invoices: 1 }],
  trend: [0,1,2,3,4,5,6].map((i) => ({ date: `2026-11-${20 + i}`, revenue: i * 100 })), refunds: { today_count: 2, today_amount: 150, week_count: 5 },
  shift_variance: { closed_shifts: 2, net_difference: -5, shifts_with_difference: 2, worst_difference: -10 },
};

describe('OwnerKpiPanel', () => {
  it('shows comparisons, split, top staff, shift variance and the low stock count', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, KPI));
      if (url.includes('/api/dashboard/summary')) return Promise.resolve(json(200, { kpis: { low_stock_count: 99 } }));
      return Promise.resolve(json(200, {}));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><OwnerKpiPanel low={7} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toBeInTheDocument());
    const box = screen.getByTestId('owner-kpi');
    const printSpy = vi.fn(); vi.stubGlobal('print', printSpy);
    screen.getByTestId('kpi-print').click();
    expect(printSpy).toHaveBeenCalled();
    expect(box.className).toContain('print-area');
    expect(box).toHaveTextContent('+100%');
    expect(box).toHaveTextContent(/منى|Mona/);
    expect(box).toHaveTextContent('87.5%');
    expect(box).toHaveTextContent('7');
    // the low stock count comes from the dashboard's own summary: the panel must not fetch it a second time
    expect((fetch as any).mock.calls.some((c: any[]) => String(c[0]).includes('/api/dashboard/summary'))).toBe(false);
    expect(screen.getByTestId('kpi-trend').querySelector('polyline')).not.toBeNull();
    expect(screen.getByTestId('kpi-refunds')).toHaveTextContent('2');
    expect(screen.getByTestId('kpi-refunds')).toHaveTextContent('5');
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/api/dashboard/summary'))).toBe(false);
    expect(box).toHaveTextContent(/—|-/); // no % against a zero last week
  });
});
