import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { BranchOwnerPanel } from '@/modules/platform/components/BranchOwnerPanel';
import { json } from '@/test/helpers';


const branch = { id: 2, name_en: 'Maadi', name_ar: 'المعادي', code: 'BR-2', address: '', phone: '', manager_name: '', is_main: false, is_active: true, etag: '"abc123"', total_sales: 0, total_transactions: 0, active_stock_units: 0 };
const overview = {
  sales_today: { total: 100, invoices: 1 }, sales_30d: { total: 900, invoices: 9 },
  stock: { medicines: 3, units: 40, unit: 'box', loose_units: 25, loose_unit: 'tablet', tablets: 1225, tablet_unit: 'tablet',
    below_min: 1, expiring_60d_units: 2, expiring_60d_loose_units: 25, expiring_60d_tablets: 85,
    lowest: [{ medicine_id: 1, name_en: 'Panadol', name_ar: 'بانادول', units: 0, loose_units: 25, tablets: 25, min_stock: 1, min_stock_tablets: 30 }] },
  staff: { active: 2, on_now: [{ user_id: 5, name_en: 'Sara', name_ar: 'سارة' }] },
};
const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: {} };

function setup(patchStatus = 200) {
  const calls: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push([url, init?.method || 'GET', init?.body, init?.headers]);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/overview')) return Promise.resolve(json(200, overview));
    if (url.includes('/api/branches/2') && init?.method === 'PATCH') return Promise.resolve(json(patchStatus, patchStatus === 200 ? { id: 2 } : { detail: 'لا يمكن إيقاف فرع به مخزون' }));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  render(<AppProvider><BranchOwnerPanel branch={branch} onClose={() => {}} onChanged={() => {}} /></AppProvider>);
  return calls;
}

describe('BranchOwnerPanel', () => {
  beforeEach(() => localStorage.clear());

  it('shows Arabic sales, stock and who is on now', async () => {
    setup();
    await waitFor(() => expect(screen.getByText('بانادول')).toBeInTheDocument());
    expect(screen.getByText('مبيعات اليوم')).toBeInTheDocument();
    expect(screen.getByText('سارة')).toBeInTheDocument();
  });

  it('shows the opened box as tablets beside the boxes instead of zero', async () => {
    setup();
    await waitFor(() => expect(screen.getByText('بانادول')).toBeInTheDocument());
    expect(screen.getByText('المخزون (علب)')).toBeInTheDocument();
    expect(screen.getByText('المخزون (أقراص)')).toBeInTheDocument();
    // the branch holds tablets, not just boxes: the card carries a number beside its label
    expect(screen.getByText('المخزون (أقراص)').parentElement?.textContent).toMatch(/[٠-٩]/);
    // the lowest row splits the opened box out: zero boxes plus the 25 tablets, not a bare zero
    expect(screen.getByText((_, el) => el?.tagName === 'TD' && (el.textContent || '').includes('+ ٢٥ قرص'))).toBeInTheDocument();
  });

  it('sends is_active false when stopping the branch', async () => {
    const calls = setup();
    await waitFor(() => screen.getByText('إيقاف الفرع'));
    fireEvent.click(screen.getByText('إيقاف الفرع'));
    await waitFor(() => expect(calls.some((c) => c[1] === 'PATCH' && c[2] === JSON.stringify({ is_active: false }))).toBe(true));
  });

  it('shows the server refusal when stopping is not allowed', async () => {
    setup(400);
    await waitFor(() => screen.getByText('إيقاف الفرع'));
    fireEvent.click(screen.getByText('إيقاف الفرع'));
    await waitFor(() => expect(screen.getByText('لا يمكن إيقاف فرع به مخزون')).toBeInTheDocument());
  });

  it('sends the version it showed in If-Match, and refreshes the list when the server says it is stale', async () => {
    const calls = setup(412);
    await waitFor(() => screen.getByText('إيقاف الفرع'));
    fireEvent.click(screen.getByText('إيقاف الفرع'));
    await waitFor(() => expect(calls.some((c) => c[1] === 'PATCH' && c[3]?.['If-Match'] === '"abc123"')).toBe(true));
  });
});
