import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { DashboardPage } from '@/modules/dashboard/pages/DashboardPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/dashboard/components/OwnerKpiPanel', () => ({ OwnerKpiPanel: () => null, default: () => null }));
vi.mock('@/modules/dashboard/components/FirstStepsChecklist', () => ({ FirstStepsChecklist: () => null, default: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const SUMMARY = {
  role_view: 'owner',
  kpis: { total_sales_today: 1500, total_profit_today: 420, transactions_today: 9, total_medicines: 40, total_stock_units: 300, inventory_value_cost: 8000, low_stock_count: 2, expired_batches_count: 1, near_expiry_batches_count: 3, pending_orders: 4 },
  sales_chart: [],
  best_sellers: [{ name_en: 'Panadol', name_ar: 'بنادول', units_sold: 12, unit: 'box' }],
  low_stock_alerts: [{ id: 3, name_en: 'Cataflam', name_ar: 'كتافلام', available_quantity: 1, min_stock: 5 }],
  near_expiry_alerts: [], recent_transactions: [], notifications: [],
};

function mount(summary: object) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'ar');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/dashboard/summary')) return Promise.resolve(json(200, summary));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><DashboardPage /></AppProvider>);
}

describe('DashboardPage owner view (Arabic)', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  });

  it('shows Arabic names for best sellers and low stock, with Arabic unit and stock wording', async () => {
    mount(SUMMARY);
    expect(await screen.findByText('بنادول', undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText('كتافلام')).toBeInTheDocument();
    expect(screen.queryByText('Panadol')).toBeNull();
    expect(screen.getByText(/عبوة/)).toBeInTheDocument();
    expect(screen.getByText('نقص')).toBeInTheDocument();
    expect(screen.getByText(/المتاح/)).toBeInTheDocument();
  });

  it('shows the Arabic all-above-minimum message when nothing is low', async () => {
    mount({ ...SUMMARY, low_stock_alerts: [] });
    expect(await screen.findByText('جميع الأصناف فوق الحد الأدنى.', undefined, { timeout: 5000 })).toBeInTheDocument();
  });

  it('shows the Arabic revenue chart title and the view-reports link', async () => {
    mount(SUMMARY);
    expect(await screen.findByText('المبيعات مقابل صافي الربح الإجمالي (ج.م)', undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.getByText('كل التقارير')).toBeInTheDocument();
  });
});
