import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

const ANALYTICS = {
  summary: { total_sales: 121057.65, total_profit: 5423.65, total_transactions: 65, avg_ticket: 517.63 },
  period: { date_from: '2026-11-02', date_to: '2026-12-01', days: 30 },
  previous_period: { date_from: '2026-10-03', date_to: '2026-11-01', total_sales: 100, total_transactions: 3, avg_ticket: 33.3 },
  change_pct: { total_sales: 12.5, total_transactions: 4 },
  daily: [],
};

describe('ReportsPage Arabic localization', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows the completed-invoices KPI in Arabic-Indic digits', async () => {
    const { findByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    expect(await findByText('الفواتير المكتملة', undefined, { timeout: 8000 })).toBeInTheDocument();
    expect(await findByText('٦٥')).toBeInTheDocument();
  });

  it('localizes the previous-period comparison dates instead of showing raw ISO', async () => {
    const { findByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    const el = await findByText(/المقارنة مع الفترة السابقة/, undefined, { timeout: 8000 });
    expect(el.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
    expect(el.textContent).toMatch(/٢٠٢٦/);
  });

  it('writes the quick-range pills in Arabic-Indic digits', async () => {
    const { findByRole } = render(<AppProvider><ReportsPage /></AppProvider>);
    expect(await findByRole('button', { name: 'آخر ٧ أيام' }, { timeout: 8000 })).toBeInTheDocument();
    expect(await findByRole('button', { name: 'آخر ٩٠ يوم' })).toBeInTheDocument();
    expect(await findByRole('button', { name: 'آخر ٣٠ يوم' })).toBeInTheDocument();
  });
});
