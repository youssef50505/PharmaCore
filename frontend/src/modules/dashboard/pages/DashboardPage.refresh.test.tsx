import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DashboardPage } from '@/modules/dashboard/pages/DashboardPage';
import { json } from '@/test/helpers';

const USER = { id: 2, username: 'ph', full_name_en: 'Pharm', full_name_ar: 'صيدلي', role: 'pharmacist', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const SUMMARY = { role_view: 'sales', kpis: { total_sales_today: 10, transactions_today: 5 }, shift_results: [], sales_chart: [], best_sellers: [], recent_transactions: [], low_stock_alerts: [] };

describe('DashboardPage refresh failure', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('says so when a new period fails to load, instead of silently showing the old period', async () => {
    let calls = 0;
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/dashboard/summary')) return Promise.resolve(++calls === 1 ? json(200, SUMMARY) : json(500, { detail: 'boom' }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><DashboardPage /></AppProvider>);
    const user = userEvent.setup();
    const weekly = (await screen.findAllByRole('button', { name: /week/i }))[0];
    await user.click(weekly);
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
});
