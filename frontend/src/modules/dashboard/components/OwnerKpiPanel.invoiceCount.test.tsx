import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { OwnerKpiPanel } from '@/modules/dashboard/components/OwnerKpiPanel';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };

const kpi = (invoices: number) => ({
  today: { revenue: 400, invoices, avg_ticket: 80 }, yesterday: { revenue: 200, invoices: 1, avg_ticket: 200 },
  last_week: { revenue: 80, invoices: 1, avg_ticket: 80 },
  vs_yesterday_pct: 100, vs_last_week_pct: null,
  payment_split: { cash: 350, card: 50, other: 0, cash_pct: 87.5, card_pct: 12.5 },
  top_staff: [], trend: [], refunds: { today_count: 0, today_amount: 0, week_count: 0 },
  shift_variance: { closed_shifts: 0, net_difference: 0, shifts_with_difference: 0, worst_difference: 0 },
});

function setup(invoices: number) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, kpi(invoices)));
    return Promise.resolve(json(200, {}));
  }));
  render(<AppProvider><OwnerKpiPanel low={0} /></AppProvider>);
}

/** The KPI cards counted invoices as «٥ فاتورة»; the counted noun changes form with the number. */
describe('OwnerKpiPanel invoice count', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('writes five invoices with the plural form', async () => {
    setup(5);
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toBeInTheDocument());
    const box = screen.getByTestId('owner-kpi');
    expect(box).toHaveTextContent(/٥ فواتير/);
    expect(box.textContent).not.toMatch(/٥ فاتورة/);
  });

  it('drops the numeral for two invoices', async () => {
    setup(2);
    await waitFor(() => expect(screen.getByTestId('owner-kpi')).toBeInTheDocument());
    expect(screen.getByTestId('owner-kpi')).toHaveTextContent(/فاتورتين/);
  });
});
