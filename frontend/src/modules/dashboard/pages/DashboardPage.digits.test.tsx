import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { DashboardPage } from '@/modules/dashboard/pages/DashboardPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/dashboard/components/OwnerKpiPanel', () => ({ OwnerKpiPanel: () => null, default: () => null }));
vi.mock('@/modules/dashboard/components/FirstStepsChecklist', () => ({ FirstStepsChecklist: () => null }));


const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const DELIVERY = { ...ADMIN, role: 'delivery', username: 'rider' };

function mount(user: object, routes: Record<string, unknown>) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'ar');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    const hit = Object.keys(routes).find((k) => url.includes(k));
    return Promise.resolve(json(200, hit ? routes[hit] : []));
  }));
  return render(<AppProvider><DashboardPage /></AppProvider>);
}

describe('Dashboard in Arabic shows Arabic-Indic digits', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  });

  it('KPI counts', async () => {
    mount(ADMIN, { '/api/dashboard/summary': { kpis: { transactions_today: 5, low_stock_count: 7, pending_orders: 3, expired_batches_count: 2, near_expiry_batches_count: 4 }, shift_results: [], sales_chart: [], best_sellers: [], recent_transactions: [] } });
    expect(await screen.findByText('٢ / ٤', undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(await screen.findByText('٧', undefined, { timeout: 5000 })).toBeInTheDocument();
    expect((await screen.findAllByText('٣', undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
    expect((await screen.findAllByText('٥', undefined, { timeout: 5000 })).length).toBeGreaterThan(0);
  });

  it('delivery attendance hours, days and times', async () => {
    mount(DELIVERY, { '/api/attendance/me': { total_hours: 7.5, days_worked: 12, checked_in_now: false, records: [{ id: 1, work_date: '2026-11-27', check_in: '2026-11-27T09:05:00', check_out: '2026-11-27T17:05:00', hours: 8, open: false }] } });
    await screen.findByText('٧س ٣٠د', undefined, { timeout: 5000 });
    expect(screen.getByText('١٢')).toBeInTheDocument();
    expect(screen.getByText('٨س ٠٠د')).toBeInTheDocument();
  });

  it('says so when the rider has no attendance records yet', async () => {
    mount(DELIVERY, { '/api/attendance/me': { total_hours: 0, days_worked: 0, checked_in_now: false, records: [] } });
    expect(await screen.findByText('لا يوجد تسجيل حضور بعد.', undefined, { timeout: 5000 })).toBeInTheDocument();
  });

  it('low-stock alert quantities use Arabic-Indic digits', async () => {
    mount(ADMIN, { '/api/dashboard/summary': { kpis: {}, shift_results: [], sales_chart: [], best_sellers: [], recent_transactions: [], low_stock_alerts: [{ id: 9, name_en: 'Panadol', name_ar: 'بانادول', available_quantity: 3, min_stock: 10 }] } });
    expect(await screen.findByText('المتاح: ٣ / الحد الأدنى: ١٠', undefined, { timeout: 5000 })).toBeInTheDocument();
  });
});
