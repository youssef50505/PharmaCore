import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

// A pharmacist: no profit permission, and the API refuses the owner-only exports to him.
const PHARMACIST = {
  id: 2, username: 'pharm', full_name_en: 'Pharmacist', full_name_ar: 'صيدلي', role: 'pharmacist',
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'p@b.c',
  permissions: { view_staff: false, see_profit: false, pages: ['reports', 'suppliers'] },
};
const ANALYTICS = {
  summary: { total_sales: 100, total_transactions: 60, avg_ticket: 1.5 },  // no total_profit: stripped by the API
  previous_period: { date_from: '2026-10-03', date_to: '2026-11-01' },
  change_pct: {}, daily: [], category_breakdown: [],
};

const OWNER = { ...PHARMACIST, id: 1, username: 'admin', role: 'admin', permissions: { view_staff: true, see_profit: true, pages: ['reports'] } };

function mockApi(user: any) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
    return Promise.resolve(json(200, []));
  }));
}

describe('ReportsPage export center shows only the exports the API will answer', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('does not offer a pharmacist the owner-only money exports', async () => {
    mockApi(PHARMACIST);
    const { findByText, queryByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    // the page itself renders with the exports a pharmacist may really use
    expect(await findByText('Sales & Profit Report')).toBeTruthy();
    // the API answers 403 for both of these to a pharmacist: no card, no dead button
    expect(queryByText('Financial & Expenses')).toBeNull();
    expect(queryByText('Supplier Payables Aging')).toBeNull();
  });

  it('still offers the owner both money exports', async () => {
    mockApi(OWNER);
    const { findByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    expect(await findByText('Financial & Expenses')).toBeTruthy();
    expect(await findByText('Supplier Payables Aging')).toBeTruthy();
  });
});
