import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { json } from './helpers';
import { backupAgeText } from '@/modules/platform/components/SystemHealthPanel';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { OwnerDigestPage } from '@/modules/dashboard/pages/OwnerDigestPage';
import { ProductMovement } from '@/modules/inventory/components/ProductMovement';

/** Every count the pages print must agree with the Arabic noun: 1, 2, 3–10 and 11+ each take their own form.
 * Lives here, not under shared/: it renders pages from several modules, and shared/ may not import modules. */

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { view_staff: true } };

function ar() {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'ar');
  localStorage.setItem('pharmacore_token', 'tok');
}

function stubFetch(routes: Array<[string, unknown]>) {
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    for (const [needle, body] of routes) {
      if (url.includes(needle)) return Promise.resolve(json(200, typeof body === 'function' ? (body as any)(o) : body));
    }
    return Promise.resolve(json(200, []));
  }));
}

describe('backupAgeText counts', () => {
  it('words hours and days with the right Arabic form', () => {
    expect(backupAgeText(1.6, true)).toBe('من ساعتين');
    expect(backupAgeText(5, true)).toBe('من ٥ ساعات');
    expect(backupAgeText(30, true)).toBe('من ٣٠ ساعة');
    expect(backupAgeText(72, true)).toBe('من ٣ أيام');
    expect(backupAgeText(96, true)).toBe('من ٤ أيام');
    expect(backupAgeText(24 * 40, true)).toBe('من ٤٠ يوم');
  });
});

describe('ExpirationsPage Arabic day counts', () => {
  const batch = (id: number, nameAr: string, daysLeft: number) => ({
    id, medicine_id: id, batch_number: `B${id}`, quantity: 4, expiry_date: '2026-01-01', days_left: daysLeft,
    medicine_name_en: 'x', medicine_name_ar: nameAr, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', cost_value: 10,
  });

  beforeEach(() => { ar(); vi.restoreAllMocks(); });

  it('says «باقي ٣ أيام» and «منذ يومين»', async () => {
    stubFetch([['/api/expirations', {
      counts: { expired: 1, critical_30: 1, warning_90: 0, safe: 0, expired_value: 10, near_expiry_value: 0 },
      buckets: { expired: [batch(11, 'أسبرين', -2)], critical_30: [batch(12, 'بنادول', 3)], warning_90: [], safe: [] },
    }]]);
    const { container } = render(<AppProvider><ExpirationsPage /></AppProvider>);
    await waitFor(() => expect(container.textContent).toContain('منذ يومين'));
    fireEvent.click(screen.getByRole('button', { name: /حرج/ }));
    await waitFor(() => expect(container.textContent).toContain('باقي ٣ أيام'));
  });
});

describe('InventoryPage Arabic batch counts', () => {
  const mk = (id: number, q: number, arName: string) => ({ id, medicine_id: id, branch_id: 1, batch_number: `B${id}`, quantity: q, expiry_date: '2027-01-01', medicine_name_en: 'x', medicine_name_ar: arName, name_en: 'x', name_ar: arName, branch_name_en: 'Main', branch_name_ar: 'الرئيسي' });

  beforeEach(() => { ar(); vi.restoreAllMocks(); });

  it('says «تم تعديل تشغيلتين» when the stocktake changed two batches', async () => {
    stubFetch([
      ['/api/inventory/overview', { valuation: {}, batches: [mk(1, 10, 'بنادول'), mk(2, 4, 'كتافلام')], reorder_suggestions: [], movements: [] }],
    ]);
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, { valuation: {}, batches: [mk(1, 10, 'بنادول')], reorder_suggestions: [], movements: [] }));
      if ((o?.method || 'GET').toUpperCase() !== 'GET') return Promise.resolve(json(200, { adjusted_count: 2 }));
      return Promise.resolve(json(200, []));
    }));
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<AppProvider><InventoryPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /الجرد الفعلي/ }));
    const inputs = await screen.findAllByLabelText(/الجرد الفعلي:/);
    fireEvent.change(inputs[0], { target: { value: '7' } });
    fireEvent.click(screen.getByRole('button', { name: /اعتماد فروقات الجرد/ }));
    await waitFor(() => expect(document.body.textContent).toContain('تشغيلتين'));
    expect(confirmSpy).toHaveBeenCalled();
  });
});

describe('ReportsPage Arabic day counts', () => {
  beforeEach(() => {
    ar();
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  });

  it('says «خلال ٣ أيام» for a three-day near-expiry window', async () => {
    stubFetch([
      ['/api/reports/analytics', { summary: { total_sales: 1000, total_profit: 200, total_transactions: 123, avg_ticket: 8 }, change_pct: {}, daily: [], previous_period: { date_from: '2026-10-01', date_to: '2026-10-30' }, highest_profit: [], employee_performance: [] }],
      ['/api/reports/employee-sales', { employees: [], totals: { transactions: 0, discounts: 0, refunds_count: 0, refunds_total: 0, total: 0 } }],
      ['/api/reports/expiry-by-branch', { near_expiry_days: 3, branches: [{ branch_name_en: 'Main', branch_name_ar: 'الرئيسي', expired_value: 0, near_value: 0, total_at_risk: 0 }], totals: { expired_value: 0, near_value: 0, total_at_risk: 0 } }],
      ['/api/reports/product-movement', { top: [], slow: [], days: 3, slow_total: 0 }],
    ]);
    const { container } = render(<AppProvider><ReportsPage /></AppProvider>);
    await waitFor(() => expect(container.textContent).toContain('خلال ٣ أيام'));
  });
});

describe('OwnerDigestPage Arabic counts', () => {
  const DIGEST = {
    date_from: '2026-12-04', date_to: '2026-12-04', vs_prev_pct: 4,
    sales: { revenue: 1000, invoices: 3, avg_ticket: 333 },
    drawer_variance: { net_difference: 0, closed_shifts: 2, shifts_with_difference: 1 },
    expiry: { expired: 0, expiring_soon: 0, near_days: 3 },
    pending_approvals: { count: 0, total_amount: 0 },
  };

  beforeEach(() => { ar(); vi.restoreAllMocks(); });

  it('says «٣ فواتير», «شفتين مقفلين» and «خلال ٣ أيام»', async () => {
    stubFetch([['/api/kpi/owner-digest', DIGEST]]);
    const { container } = render(<AppProvider><OwnerDigestPage /></AppProvider>);
    await waitFor(() => expect(container.textContent).toContain('٣ فواتير'));
    expect(container.textContent).toContain('شفتين مقفلين');
    expect(container.textContent).toContain('خلال ٣ أيام');
  });
});

describe('ProductMovement Arabic counts', () => {
  const MOVEMENT = {
    top: [], slow: [{ medicine_id: 1, name_en: 'x', name_ar: 'صنف راكد', quantity: 1, revenue: 0 }],
    days: 3, slow_total: 1, slow_days: 3, slow_stock_cost_value: 10,
  };

  beforeEach(() => { ar(); vi.restoreAllMocks(); });

  it('says «آخر ٣ أيام» and «٧ أيام» on the day buttons', async () => {
    stubFetch([['/api/reports/product-movement', MOVEMENT]]);
    const { container } = render(<AppProvider><ProductMovement /></AppProvider>);
    await waitFor(() => expect(container.textContent).toContain('آخر ٣ أيام'));
    expect(container.textContent).toContain('٧ أيام');
    expect(container.textContent).toContain('٣٠ يوم');
  });
});
