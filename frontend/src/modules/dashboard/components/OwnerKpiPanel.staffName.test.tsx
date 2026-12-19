import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { OwnerKpiPanel } from '@/modules/dashboard/components/OwnerKpiPanel';
import { json } from '@/test/helpers';

// The panel is printed for the owner: a staff name cut off with an ellipsis is a name the reader cannot act on, and
// the paper has room to wrap (#2109).
const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };
const LONG = 'Dr. Mostafa Abdelrahman El-Sharkawy';
const KPI = {
  today: { revenue: 400, invoices: 3, avg_ticket: 133.33 }, yesterday: { revenue: 200, invoices: 1, avg_ticket: 200 }, last_week: { revenue: 80, invoices: 1, avg_ticket: 80 },
  vs_yesterday_pct: 100, vs_last_week_pct: null,
  payment_split: { cash: 350, card: 50, other: 0, cash_pct: 87.5, card_pct: 12.5 },
  top_staff: [{ user_id: 4, name_ar: 'منى', name_en: LONG, role: 'pharmacist', total: 250, invoices: 1 }],
  trend: [], refunds: { today_count: 0, today_amount: 0, week_count: 0 },
  shift_variance: { closed_shifts: 0, net_difference: 0, shifts_with_difference: 0, worst_difference: 0 },
};

describe('OwnerKpiPanel staff names', () => {
  it('wraps a long staff name instead of cutting it with an ellipsis', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, KPI));
      return Promise.resolve(json(200, {}));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><OwnerKpiPanel low={7} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toBeInTheDocument());
    const row = screen.getByTestId('kpi-top-staff').querySelector('li span') as HTMLElement;
    expect(row.textContent).toContain(LONG);
    expect(row.className).not.toContain('truncate');
  });
});
