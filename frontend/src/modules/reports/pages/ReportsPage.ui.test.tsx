import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { CATEGORY_AR, ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { view_staff: true } };
const ANALYTICS = {
  summary: { total_sales: 100, total_profit: 20, total_transactions: 60, avg_ticket: 1.5 },
  previous_period: { date_from: '2026-10-03', date_to: '2026-11-01' },
  change_pct: {}, daily: [], category_breakdown: [{ category: 'Diabetes', revenue: 10, units: 1, profit: 2 }],
};

function mockApi(seen: string[]) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    seen.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
    if (url.includes('/api/reports/export')) return Promise.resolve(new Response('x', { status: 200, headers: { 'content-type': 'application/pdf' } }));
    return Promise.resolve(json(200, []));
  }));
}

describe('ReportsPage date range, categories and financial export', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} }));
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('has an Arabic label for every built-in medicine category', () => {
    for (const c of ['Analgesics', 'Antibiotics', 'Cardiovascular', 'Diabetes', 'Gastrointestinal', 'Respiratory', 'Anticoagulants', 'Cold & Flu', 'Vitamins', 'Topical', 'Allergy', 'First Aid', 'General']) {
      expect(CATEGORY_AR[c], c).toBeTruthy();
    }
  });

  it('tells the user when the start date is after the end date and sends no export for that range', async () => {
    const seen: string[] = [];
    mockApi(seen);
    const { findAllByLabelText, findByTestId, getAllByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    const from = (await findAllByLabelText('من تاريخ'))[0];
    await findAllByLabelText('إلى تاريخ');
    fireEvent.change(from, { target: { value: '2999-01-01' } });
    expect(await findByTestId('an-range-error')).toHaveTextContent('تاريخ البداية لازم يكون قبل تاريخ النهاية');
    const before = seen.length;
    // find the card by its title: a positional index broke every time the grid gained a report
    const financialCard = getAllByText('التقرير المالي والمصروفات')[0].closest('div.rounded-2xl') as HTMLElement;
    fireEvent.click(within(financialCard).getByText('PDF'));
    await new Promise((r) => setTimeout(r, 50));
    expect(seen.slice(before).some((u) => u.includes('/api/reports/export'))).toBe(false);
  });

  it('sends the on-screen period with the financial export', async () => {
    const seen: string[] = [];
    mockApi(seen);
    const { findAllByLabelText, getAllByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    await findAllByLabelText('من تاريخ');
    // attendance card comes first for the owner, then sales, sales by medicine, inventory, low stock, expired, financial
    const financialCard = getAllByText('التقرير المالي والمصروفات')[0].closest('div.rounded-2xl') as HTMLElement;
    fireEvent.click(within(financialCard).getByText('PDF'));
    await waitFor(() => expect(seen.some((u) => u.includes('report_type=financial'))).toBe(true));
    const url = seen.find((u) => u.includes('report_type=financial'))!;
    expect(url).toMatch(/date_from=\d{4}-\d{2}-\d{2}/);
    expect(url).toMatch(/date_to=\d{4}-\d{2}-\d{2}/);
  });
});
