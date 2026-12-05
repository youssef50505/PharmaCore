/**
 * Inventory page matrix: what the screen shows, what it sends, and what it refuses.
 *
 * happy path   valuation strip, batch table, reorder table, movement ledger
 * edges        empty results, expired rows, paging, debounced search, status filter
 * permissions  the tiles a role may see, the adjust form a role may open
 * concurrency  a double click on Apply Stocktake Counts sends one write, not two
 *
 * The backend matrix (backend/tests/test_inventory_page_matrix.py) owns the server side of the
 * same contract; this file owns the payload the page reads and the calls it makes.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const person = (role: string) => ({
  id: 1, username: role, full_name_en: 'Person', full_name_ar: 'شخص', role,
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
});

const batch = (id: number, over: Record<string, any> = {}) => ({
  id, medicine_id: 100 + id, branch_id: 1, batch_number: `B${id}`,
  quantity: 10, purchase_price: 5, selling_price: 9,
  expiry_date: '2027-01-01', days_left: 30, status: 'active',
  medicine_name_en: `Med ${id}`, medicine_name_ar: `دواء ${id}`,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', ...over,
});

const payload = (over: Record<string, any> = {}) => ({
  valuation: { total_active_units: 24, total_active_units_unit: 'box_equivalent', total_batches: 2, retail_value: 216, cost_value: 120, potential_profit: 96 },
  batches: [batch(1), batch(2)],
  batches_total: 2,
  reorder_suggestions: [],
  movements: [],
  ...over,
});

const REORDER_ROW = {
  medicine_id: 501, name_en: 'Augmentin 1g', name_ar: 'أوجمنتين',
  available_quantity: 3, min_stock: 20, avg_daily_sales: 1.5, days_of_cover: 2,
  on_order_qty: 12, suggested_order_qty: 45, estimated_cost: 450,
  best_supplier_id: 7, best_supplier_name_en: 'Ibnsina Pharma', best_supplier_name_ar: 'ابن سينا',
  best_unit_price: 10, best_lead_days: 3, best_min_order_qty: 25, estimated_cost_best: 450,
};

const MOVEMENTS = [
  { id: 1, medicine_name_en: 'Med 1', medicine_name_ar: 'دواء 1', batch_number: 'B1', movement_type: 'adjustment_in', quantity_change: 5, reason: 'shelf fix', user_name: 'Owner', created_at: '2026-12-01T09:00:00' },
  { id: 2, medicine_name_en: 'Med 2', medicine_name_ar: 'دواء 2', batch_number: 'B2', movement_type: 'damage', quantity_change: -2, reason: 'crushed', user_name: 'Owner', created_at: '2026-12-01T09:05:00' },
];

type Call = { method: string; url: string; body: any };

function mount(role = 'admin', opts: { payload?: any; morePayload?: any; onWrite?: (url: string) => Promise<Response> } = {}) {
  const calls: Call[] = [];
  localStorage.setItem('pharmacore_token', 'tok');
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal('fetch', vi.fn((url: any, o?: RequestInit) => {
    const path = String(url);
    const method = (o?.method || 'GET').toUpperCase();
    calls.push({ method, url: path, body: o?.body ? JSON.parse(String(o.body)) : null });
    if (path.includes('/api/auth/me')) return Promise.resolve(json(200, person(role)));
    if (method !== 'GET') {
      return opts.onWrite ? opts.onWrite(path) : Promise.resolve(json(200, { adjusted_count: 1, new_quantity: 15 }));
    }
    if (path.includes('/api/inventory/overview')) {
      if (path.includes('batch_offset')) return Promise.resolve(json(200, opts.morePayload ?? payload()));
      return Promise.resolve(json(200, opts.payload ?? payload()));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
  return calls;
}

const overviewCalls = (calls: Call[]) => calls.filter((c) => c.url.includes('/api/inventory/overview'));
const tab = (name: RegExp) => userEvent.click(screen.getByRole('button', { name }));

describe('Inventory page — valuation strip', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('shows cost, retail and profit tiles when the server sends those fields', async () => {
    mount('admin');
    expect(await screen.findByText('Cost Valuation')).toBeInTheDocument();
    expect(screen.getByText('Retail Valuation')).toBeInTheDocument();
    expect(screen.getByText('Potential Gross Profit')).toBeInTheDocument();
    expect(screen.getByText('Total stock (boxes equivalent)')).toBeInTheDocument();
    expect(screen.getByText('24')).toBeInTheDocument();
    expect(screen.getByText('2 active batches')).toBeInTheDocument();
  });

  it('hides the cost and profit tiles when the payload omits them (the pharmacist contract)', async () => {
    mount('pharmacist', { payload: payload({ valuation: { total_active_units: 24, total_batches: 2, retail_value: 216 } }) });
    expect(await screen.findByText('Retail Valuation')).toBeInTheDocument();
    expect(screen.queryByText('Cost Valuation')).not.toBeInTheDocument();
    expect(screen.queryByText('Potential Gross Profit')).not.toBeInTheDocument();
  });
});

describe('Inventory page — batch stock tab', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('renders one row per batch with the columns the table promises', async () => {
    mount('admin');
    const row = (await screen.findByText('Med 1')).closest('tr') as HTMLElement;
    expect(row).toHaveTextContent('B1');
    expect(row).toHaveTextContent('Main');
    expect(row).toHaveTextContent('01/01/2027');
    expect(row).toHaveTextContent('30d');
    expect(row).toHaveTextContent('10');
    expect(row).toHaveTextContent('active');
  });

  it('labels an expired row and shows the days already past as negative', async () => {
    mount('admin', { payload: payload({ batches: [batch(3, { status: 'expired', days_left: -3 })], batches_total: 1 }) });
    const row = (await screen.findByText('Med 3')).closest('tr') as HTMLElement;
    expect(row).toHaveTextContent('expired');
    expect(row).toHaveTextContent('(-3d)');
  });

  it('shows the empty state when nothing matches', async () => {
    mount('admin', { payload: payload({ batches: [], batches_total: 0 }) });
    expect(await screen.findByText('No matching batches found.')).toBeInTheDocument();
  });

  it('sends the typed search to the server after the debounce', async () => {
    const calls = mount('admin');
    await screen.findByText('Med 1');
    await userEvent.type(screen.getByPlaceholderText(/Filter by medicine/), 'panadol');
    await waitFor(() => expect(overviewCalls(calls).some((c) => c.url.includes('batch_search=panadol'))).toBe(true));
  });

  it('sends the status filter the person picked', async () => {
    const calls = mount('admin');
    await screen.findByText('Med 1');
    await userEvent.click(screen.getByRole('button', { name: 'Expired' }));
    await waitFor(() => expect(overviewCalls(calls).some((c) => c.url.includes('batch_status=expired'))).toBe(true));
  });

  it('Load more asks for the next page and appends without repeating a row', async () => {
    const calls = mount('admin', {
      payload: payload({ batches: [batch(1), batch(2)], batches_total: 4 }),
      // the second page overlaps by one row on purpose: the page must not print it twice
      morePayload: payload({ batches: [batch(2), batch(3)], batches_total: 4 }),
    });
    await screen.findByText('Med 1');
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('Med 3')).toBeInTheDocument();
    expect(screen.getAllByText('Med 2')).toHaveLength(1);
    expect(overviewCalls(calls).some((c) => c.url.includes('batch_offset=2'))).toBe(true);
    expect(screen.getByText('Showing 3 of 4 batches')).toBeInTheDocument();
  });
});

describe('Inventory page — reorder, movements', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('prints the suggested quantity, the supplier and its estimate', async () => {
    mount('admin', { payload: payload({ reorder_suggestions: [REORDER_ROW] }) });
    await screen.findByText('Med 1');
    await tab(/Reorder Suggestions/);
    expect(await screen.findByText('Augmentin 1g')).toBeInTheDocument();
    expect(screen.getByText('+45')).toBeInTheDocument();
    expect(screen.getByText('12')).toBeInTheDocument(); // open PO stock is visible so nobody double-orders
    expect(screen.getByText('Ibnsina Pharma')).toBeInTheDocument();
    expect(screen.getByText(/3 days/)).toBeInTheDocument();
    expect(screen.getByText(/min 25/)).toBeInTheDocument(); // the supplier's minimum order explains the estimate
  });

  it('Create Purchase Order moves to the suppliers page', async () => {
    mount('admin', { payload: payload({ reorder_suggestions: [REORDER_ROW] }) });
    await screen.findByText('Med 1');
    await tab(/Reorder Suggestions/);
    await userEvent.click(await screen.findByRole('button', { name: /Create Purchase Order/ }));
    await waitFor(() => expect(window.location.hash).toMatch(/suppliers/));
  });

  it('signs each movement so a deduction reads as a loss', async () => {
    mount('admin', { payload: payload({ movements: MOVEMENTS }) });
    await screen.findByText('Med 1');
    await tab(/Movement Ledger/);
    const plus = (await screen.findByText('+5')).closest('tr') as HTMLElement;
    const minus = screen.getByText('-2').closest('tr') as HTMLElement;
    expect(plus).toHaveTextContent('shelf fix');
    expect(minus).toHaveTextContent('crushed');
    expect(minus).toHaveTextContent('Damaged write-off');
  });
});

describe('Inventory page — permissions', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('an assistant cannot open the adjust form', async () => {
    mount('assistant');
    await screen.findByText('Med 1');
    await tab(/Adjust \/ Damage \/ Return/);
    expect(await screen.findByText('Insufficient role permissions to adjust stock.')).toBeInTheDocument();
    expect(screen.queryByText('Apply Stock Adjustment')).not.toBeInTheDocument();
  });

  it('a pharmacist can open the adjust form', async () => {
    mount('pharmacist');
    await screen.findByText('Med 1');
    await tab(/Adjust \/ Damage \/ Return/);
    expect(await screen.findByRole('button', { name: 'Apply Stock Adjustment' })).toBeInTheDocument();
  });

  it('an owner-role account can open the adjust form', async () => {
    // the API lets an 'owner' row through every 'admin' check (ROLE_ALIASES owner -> admin); the screen must too
    mount('owner');
    await screen.findByText('Med 1');
    await tab(/Adjust \/ Damage \/ Return/);
    expect(await screen.findByRole('button', { name: 'Apply Stock Adjustment' })).toBeInTheDocument();
  });

  it('the adjust request carries the chosen batch own medicine and branch', async () => {
    const calls = mount('admin');
    await screen.findByText('Med 1');
    await tab(/Adjust \/ Damage \/ Return/);
    const form = screen.getByRole('button', { name: 'Apply Stock Adjustment' }).closest('form') as HTMLFormElement;
    await userEvent.selectOptions(within(form).getAllByRole('combobox')[0], '2');
    await userEvent.type(screen.getByPlaceholderText(/Crushed box/), 'broken box');
    await userEvent.click(screen.getByRole('button', { name: 'Apply Stock Adjustment' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/inventory/adjust'))).toBe(true));
    const post = calls.find((c) => c.url.includes('/api/inventory/adjust'))!;
    expect(post.body).toMatchObject({ batch_id: 2, medicine_id: 102, branch_id: 1, movement_type: 'adjustment_in', quantity: 5 });
  });

  it('refuses to submit an adjustment with no batch selected', async () => {
    const calls = mount('admin');
    await screen.findByText('Med 1');
    await tab(/Adjust \/ Damage \/ Return/);
    const form = screen.getByRole('button', { name: 'Apply Stock Adjustment' }).closest('form') as HTMLFormElement;
    fireEvent.submit(form); // the browser's own `required` check is not what we are testing here
    expect(await screen.findByText('Please select a batch')).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('/api/inventory/adjust'))).toBe(false);
  });
});

describe('Inventory page — failure and double submit', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('tells the person when the overview call fails, and keeps the page usable', async () => {
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: any) => {
      if (String(url).includes('/api/auth/me')) return Promise.resolve(json(200, person('admin')));
      if (String(url).includes('/api/inventory/overview')) return Promise.resolve(json(500, { detail: 'Inventory service down' }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><InventoryPage /></AppProvider>);
    expect(await screen.findByRole('alert')).toHaveTextContent(/Inventory service down|error|failed/i);
    expect(screen.getByRole('button', { name: /Batch Stock/ })).toBeInTheDocument();
  });

  it('a double click on Apply Stocktake Counts sends one write', async () => {
    const calls: Call[] = [];
    let release!: () => void;
    localStorage.setItem('pharmacore_token', 'tok');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    vi.stubGlobal('fetch', vi.fn((url: any, o?: RequestInit) => {
      const path = String(url);
      const method = (o?.method || 'GET').toUpperCase();
      calls.push({ method, url: path, body: o?.body ? JSON.parse(String(o.body)) : null });
      if (path.includes('/api/auth/me')) return Promise.resolve(json(200, person('admin')));
      if (method === 'POST' && path.includes('/api/inventory/stocktake')) {
        return new Promise<Response>((resolve) => { release = () => resolve(json(200, { adjusted_count: 1 })); });
      }
      if (path.includes('/api/inventory/overview')) return Promise.resolve(json(200, payload()));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><InventoryPage /></AppProvider>);
    await screen.findByText('Med 1');
    await tab(/Physical Stocktake/);
    await userEvent.type(await screen.findByLabelText(/Physical count: Med 1 B1/), '7');
    const apply = screen.getByRole('button', { name: /Apply Stocktake Counts/ });
    fireEvent.click(apply);
    fireEvent.click(apply);
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/inventory/stocktake'))).toBe(true));
    const writes = calls.filter((c) => c.method === 'POST' && c.url.endsWith('/api/inventory/stocktake'));
    expect(writes).toHaveLength(1);
    release();
  });
});
