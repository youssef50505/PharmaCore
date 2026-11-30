import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DashboardPage } from '@/modules/dashboard/pages/DashboardPage';
import { json } from '@/test/helpers';

/*
 Test cases (component level, fetch mocked):
  DV-01 owner view shows sales, profit and stock value cards
  DV-02 counter-role view (own sales) shows no profit and no stock cards
  DV-03 a period button reloads the summary with that period in the query string
  DV-04 first load failure shows the retry block and Retry loads the data
  DV-05 recent transactions: walk-in name in Arabic, empty list shows the empty row
*/

vi.mock('@/modules/dashboard/components/OwnerKpiPanel', () => ({ OwnerKpiPanel: () => null, default: () => null }));
vi.mock('@/modules/dashboard/components/FirstStepsChecklist', () => ({ FirstStepsChecklist: () => null, default: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const PHARMACIST = { ...ADMIN, id: 2, username: 'ph', role: 'pharmacist' };
const OWNER_SUMMARY = {
  role_view: 'owner',
  kpis: { total_sales_today: 1500, total_profit_today: 420, transactions_today: 9, total_medicines: 40, total_stock_units: 300, inventory_value_cost: 8000, low_stock_count: 2, expired_batches_count: 1, near_expiry_batches_count: 3, pending_orders: 4 },
  sales_chart: [], best_sellers: [], low_stock_alerts: [], near_expiry_alerts: [], recent_transactions: [], notifications: [],
};
const OWN_SUMMARY = { role_view: 'sales', kpis: { total_sales_today: 250, transactions_today: 3 }, sales_chart: [], recent_transactions: [
  { id: 1, invoice_number: 'INV-77', customer_name: 'Walk-in', customer_name_ar: 'عميل نقدي', payment_method: 'cash', total_amount: 250, created_at: '2026-11-30T12:00:00' },
] };

function mount(user: object, summary: (url: string) => Response | Promise<Response>, lang = 'en') {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  const f = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/dashboard/summary')) return Promise.resolve(summary(url));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', f);
  render(<AppProvider><DashboardPage /></AppProvider>);
  return f;
}

describe('DashboardPage role views', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  });

  it('DV-01 owner sees sales, profit and stock value', async () => {
    mount(ADMIN, () => json(200, OWNER_SUMMARY));
    expect(await screen.findByText('Profit today', { exact: false }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText('40 / 300')).toBeInTheDocument();
    expect(screen.getByText('1 / 3')).toBeInTheDocument();
  });

  it('DV-02 counter role has no profit or stock cards', async () => {
    mount(PHARMACIST, () => json(200, OWN_SUMMARY));
    expect(await screen.findByText('INV-77', undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByText(/profit/i)).toBeNull();
    expect(screen.queryByText(/valuation/i)).toBeNull();
  });

  it('DV-03 period button asks the server for that period', async () => {
    const f = mount(PHARMACIST, () => json(200, OWN_SUMMARY));
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole('button', { name: /month/i }))[0]);
    await vi.waitFor(() => {
      expect(f.mock.calls.some(([u]) => String(u).includes('/api/dashboard/summary?period=monthly'))).toBe(true);
    });
  });

  it('DV-04 first load failure shows retry, and retry loads the data', async () => {
    let n = 0;
    mount(PHARMACIST, () => (++n === 1 ? json(500, { detail: 'boom' }) : json(200, OWN_SUMMARY)));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /retry/i }, { timeout: 5000 }));
    expect(await screen.findByText('INV-77', undefined, { timeout: 5000 })).toBeInTheDocument();
  });

  it('DV-05 empty recent sales shows the empty row; Arabic shows the Arabic walk-in name', async () => {
    mount(PHARMACIST, () => json(200, { ...OWN_SUMMARY, recent_transactions: [] }));
    expect(await screen.findByText(/no sales yet/i, undefined, { timeout: 5000 })).toBeInTheDocument();
  });

  it('DV-05b Arabic walk-in customer name', async () => {
    mount(PHARMACIST, () => json(200, OWN_SUMMARY), 'ar');
    expect(await screen.findByText('عميل نقدي', undefined, { timeout: 5000 })).toBeInTheDocument();
  });
});
