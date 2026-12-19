import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { view_staff: true } };

// VAT configured: the summary is gross of it, the medicine table is net of it, and the two differ by the tax.
const ANALYTICS = {
  summary: { total_sales: 31057.65, total_profit: 5453.65, total_transactions: 60, avg_ticket: 517.63, tax_collected: 3814.1, sales_excluding_tax: 27243.55 },
  change_pct: {}, daily: [], previous_period: { date_from: '2026-10-01', date_to: '2026-10-30' },
  highest_profit: [], employee_performance: [],
};
const MED = { rows: [], totals: { medicines: 0, units_sold: 0, units_by_unit: [], revenue: 27243.55, profit: 4000 } };
const EMP = { employees: [], totals: { transactions: 0, discounts: 0, refunds_count: 0, refunds_total: 0, total: 0 } };
const EXPIRY = { near_expiry_days: 60, branches: [], totals: { expired_value: 0, near_value: 0, total_at_risk: 0 } };

describe('the reports page says what each sales total includes', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
      if (url.includes('/api/reports/sales-by-medicine')) return Promise.resolve(json(200, MED));
      if (url.includes('/api/reports/employee-sales')) return Promise.resolve(json(200, EMP));
      if (url.includes('/api/reports/expiry-by-branch')) return Promise.resolve(json(200, EXPIRY));
      return Promise.resolve(json(200, []));
    }));
  });

  it('labels the summary as including VAT and the medicine revenue as excluding it, and shows the tax', async () => {
    render(<AppProvider><ReportsPage /></AppProvider>);
    const note = await screen.findByTestId('sales-basis-note');
    // the note names the tax collected and says which figure is which, so the two totals are explained
    expect(note.textContent).toContain('شامل الضريبة');
    expect(note.textContent).toContain('من غير الضريبة');
    expect(screen.getByText(/إجمالي المبيعات \(شامل الضريبة\)/)).toBeInTheDocument();
    expect(screen.getByText(/الإيراد \(من غير الضريبة\)/)).toBeInTheDocument();
  });

  it('says nothing about a tax split when the server reports no tax at all', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, { ...ANALYTICS, summary: { ...ANALYTICS.summary, tax_collected: undefined, sales_excluding_tax: undefined } }));
      if (url.includes('/api/reports/sales-by-medicine')) return Promise.resolve(json(200, MED));
      if (url.includes('/api/reports/employee-sales')) return Promise.resolve(json(200, EMP));
      if (url.includes('/api/reports/expiry-by-branch')) return Promise.resolve(json(200, EXPIRY));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><ReportsPage /></AppProvider>);
    await screen.findByText(/إجمالي المبيعات/);
    await waitFor(() => expect(screen.queryByTestId('sales-basis-note')).toBeNull());
  });
});
