import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const OWNER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { view_staff: true, see_profit: true } };
const PHARMACIST = { ...OWNER, id: 2, username: 'pharm', role: 'pharmacist', permissions: { view_staff: false, see_profit: false } };
const ANALYTICS = {
  summary: { total_sales: 180.5, total_profit: 40, total_transactions: 2, avg_ticket: 90.25 },
  previous_period: { date_from: '2026-10-03', date_to: '2026-11-01' },
  change_pct: {},
  daily: [],
  category_breakdown: [],
};
// The service drops `profit` for a reader without see_profit, so the mock does the same.
const MEDICINES = {
  period: { from: '2026-11-01', to: '2026-11-30', days: 30 },
  rows: [
    { medicine_id: 1, name_en: 'Panadol', name_ar: 'بنادول', units_sold: 45, unit: 'tablet', revenue: 120.5, profit: 30 },
    { medicine_id: 2, name_en: 'Vitamin C', name_ar: 'فيتامين سي', units_sold: 3, unit: 'box', revenue: 60, profit: 10 },
  ],
  totals: { medicines: 2, units_by_unit: [{ unit: 'box', units_sold: 3 }, { unit: 'tablet', units_sold: 45 }], revenue: 180.5, profit: 40 },
};

function mockApi(user: any, withProfit: boolean) {
  const medicines = withProfit
    ? MEDICINES
    : { ...MEDICINES, rows: MEDICINES.rows.map(({ profit, ...r }) => r), totals: { ...MEDICINES.totals, profit: undefined } };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/reports/sales-by-medicine')) return Promise.resolve(json(200, medicines));
    if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
    return Promise.resolve(json(200, []));
  }));
}

const renderPage = () => render(<AppProvider><ReportsPage /></AppProvider>);

describe('ReportsPage on-screen sales by medicine table', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('shows every medicine sold in the period with its quantity in its own unit and the period total', async () => {
    mockApi(OWNER, true);
    renderPage();
    const table = await screen.findByTestId('sales-by-medicine-table');
    const rows = Array.from(table.querySelectorAll('tbody tr')).map((tr) => tr.textContent || '');
    expect(rows.length).toBe(2);
    expect(rows[0]).toContain('بنادول');
    // 45 tablets, not "45 boxes": the unit the report counted in comes with the number
    expect(rows[0]).toContain('قرص');
    expect(rows[1]).toContain('علبة');
    const foot = table.querySelector('tfoot')?.textContent || '';
    expect(foot).toContain('الإجمالي');
    expect(foot).toContain('٤٥ قرص');
    expect(foot).toContain('٣ علبة');
  });

  it('hides the profit column below 640px so a phone never scrolls sideways', async () => {
    mockApi(OWNER, true);
    renderPage();
    const table = await screen.findByTestId('sales-by-medicine-table');
    const profitHead = Array.from(table.querySelectorAll('thead th')).find((th) => th.textContent === 'الربح');
    expect(profitHead).toBeTruthy();
    // the same rule in both languages: present on a wide window, gone under sm (640px)
    expect(profitHead!.className).toContain('hidden');
    expect(profitHead!.className).toContain('sm:table-cell');
    const firstRow = table.querySelectorAll('tbody tr')[0];
    const cells = firstRow.querySelectorAll('td');
    expect(cells[cells.length - 1].className).toContain('sm:table-cell');
    // quantity and revenue stay visible at every width
    expect(table.querySelectorAll('thead th')[1].className).not.toContain('hidden');
    expect(table.querySelectorAll('thead th')[2].className).not.toContain('hidden');
  });

  it('does not offer a profit column to a reader the server does not send profit to', async () => {
    mockApi(PHARMACIST, false);
    renderPage();
    const table = await screen.findByTestId('sales-by-medicine-table');
    const heads = Array.from(table.querySelectorAll('thead th')).map((th) => th.textContent || '');
    // the column now says what it includes: revenue without the VAT the summary above carries (#1445)
    expect(heads).toContain('الإيراد (من غير الضريبة)');
    expect(heads).not.toContain('الربح');
    expect(table.textContent).toContain('بنادول');
  });
});
