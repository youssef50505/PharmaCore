import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const PHARMACIST = { id: 2, username: 'pharm', full_name_en: 'Pharm', full_name_ar: 'صيدلي', role: 'pharmacist', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'p@b.c', permissions: { view_staff: false, see_profit: false } };
const ANALYTICS = {
  summary: { total_sales: 0, total_transactions: 0, avg_ticket: 0 },
  previous_period: { date_from: '2026-10-03', date_to: '2026-11-01' },
  change_pct: {},
  daily: [],
  category_breakdown: [],
};
// The service never sends cost or margin to a pharmacist, so the payload here has none either.
const EXPIRY = {
  today: '2026-12-05',
  near_expiry_days: 60,
  rows: [
    { batch_id: 11, medicine_id: 1, name_en: 'Concor', name_ar: 'كونكور', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
      batch_number: 'B-EXP-1', expiry_date: '2026-12-01', days_left: -4, quantity: 3, loose_units: 0, tablets_per_box: 20,
      sale_value: 300, supplier_name_en: 'Nile Co', supplier_name_ar: 'شركة النيل', purchase_order_id: null, returnable: false, bucket: 'expired' },
    { batch_id: 12, medicine_id: 2, name_en: 'Augmentin', name_ar: 'أوجمنتين', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
      batch_number: 'B-NEAR-1', expiry_date: '2026-12-20', days_left: 15, quantity: 2, loose_units: 7, tablets_per_box: 20,
      sale_value: 235, supplier_name_en: 'Nile Co', supplier_name_ar: 'شركة النيل', purchase_order_id: 77, returnable: true, bucket: 'within_30' },
  ],
  totals: { batches: 2, sale_value: 535, by_bucket: [{ bucket: 'expired', batches: 1, sale_value: 300 }, { bucket: 'within_30', batches: 1, sale_value: 235 }, { bucket: 'within_window', batches: 0, sale_value: 0 }] },
};

function mockApi() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, PHARMACIST));
    if (url.includes('/api/reports/expiry-action')) return Promise.resolve(json(200, EXPIRY));
    if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, ANALYTICS));
    return Promise.resolve(json(200, []));
  }));
}

describe('ReportsPage expiry action list', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('lists each batch with its days left, sellable units and what it would still sell for', async () => {
    mockApi();
    render(<AppProvider><ReportsPage /></AppProvider>);
    const table = await screen.findByTestId('expiry-action-table');
    const rows = Array.from(table.querySelectorAll('tbody tr')).map((tr) => tr.textContent || '');
    expect(rows.length).toBe(2);
    expect(rows[0]).toContain('كونكور');
    expect(rows[0]).toContain('B-EXP-1');
    // an expired batch says so and offers the action a pharmacist can take
    expect(rows[0]).toContain('شيلها من الرف');
    // a batch that came in on a purchase order can go back to the supplier instead
    expect(rows[1]).toContain('رجّعها للمورد');
    // loose tablets of an opened box are part of the quantity, not a separate row
    expect(rows[1]).toContain('٧');
    const head = table.querySelector('thead')?.textContent || '';
    expect(head).toContain('قيمة البيع');
  });

  it('never shows cost or margin to a pharmacist', async () => {
    mockApi();
    render(<AppProvider><ReportsPage /></AppProvider>);
    const table = await screen.findByTestId('expiry-action-table');
    const text = table.textContent || '';
    for (const word of ['التكلفة', 'الربح', 'هامش']) {
      expect(text).not.toContain(word);
    }
  });
});
