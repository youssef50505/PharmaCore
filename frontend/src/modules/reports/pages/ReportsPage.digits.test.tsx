import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { view_staff: true } };

const ANALYTICS = {
  summary: { total_sales: 1000, total_profit: 200, total_transactions: 123, avg_ticket: 8 },
  change_pct: {}, daily: [], previous_period: { date_from: '2026-10-01', date_to: '2026-10-30' },
  highest_profit: [{ medicine_id: 1, name_en: 'A', name_ar: 'أ', units_sold: 45, unit: 'box', revenue: 10, profit: 5 }],
  employee_performance: [{ name_en: 'E', name_ar: 'ي', role: 'cashier', transactions: 67, revenue: 10 }],
};
const EMP = { employees: [{ user_id: 2, name_en: 'E', name_ar: 'ي', role: 'cashier', transactions: 89, avg_ticket: 1, discounts: 0, refunds_count: 12, refunds_total: 3, total: 9 }], totals: { transactions: 89, discounts: 0, refunds_count: 12, refunds_total: 3, total: 9 } };
const EXPIRY = { near_expiry_days: 60, branches: [{ branch_id: 1, name_en: 'Main', name_ar: 'الرئيسي', expired_value: 1, expired_batches: 34, near_value: 2, near_batches: 56, total_at_risk: 3 }], totals: { expired_value: 1, near_value: 2, total_at_risk: 3 } };

describe('ReportsPage Arabic digits', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
      if (url.includes('/api/reports/employee-sales')) return Promise.resolve(json(200, EMP));
      if (url.includes('/api/reports/expiry-by-branch')) return Promise.resolve(json(200, EXPIRY));
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows refund and batch counts, near-expiry days, units sold and employee invoice counts in Arabic-Indic digits', async () => {
    const { container } = render(<AppProvider><ReportsPage /></AppProvider>);
    await waitFor(() => expect(container.textContent).toContain('(٣٤)')); // expired batches
    const text = container.textContent || '';
    expect(text).toContain('(٥٦)');
    expect(text).toContain('خلال ٦٠ يوم');
    expect(text).toContain('٤٥'); // units sold
    expect(text).toContain('٦٧ فاتورة');
    expect(text).toContain('١٢ ('); // refunds count in the employee table
  });
});
