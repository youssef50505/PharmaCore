import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BATCH = { id: 3, medicine_id: 5, branch_id: 1, batch_number: 'B1', quantity: 10, expiry_date: '2027-01-01', medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', name_en: 'Panadol', name_ar: 'بنادول' };
const OVERVIEW = { valuation: {}, batches: [BATCH], reorder_suggestions: [], movements: [] };
const delay = (ms: number, v: Response) => new Promise<Response>((r) => setTimeout(() => r(v), ms));

let writes: { url: string; method: string }[];
function setup(extra?: (url: string, method: string) => Promise<Response> | null) {
  writes = [];
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'en');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    const e = extra?.(url, method);
    if (e) return e;
    if (method !== 'GET') { writes.push({ url, method }); return delay(60, json(200, { id: 9, adjusted_count: 1 })); }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
}

describe('Inventory writes', () => {
  beforeEach(() => setup());

  it('submitting the adjustment form twice sends one POST', async () => {
    render(<AppProvider><InventoryPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /Adjust \/ Damage/ }));
    const form = (await waitFor(() => { const f = document.querySelector('form'); expect(f).toBeTruthy(); return f; })) as HTMLFormElement;
    const sel = form.querySelector('select') as HTMLSelectElement;
    fireEvent.change(sel, { target: { value: '3' } });
    fireEvent.change(Array.from(form.querySelectorAll('input[required]')).pop() as HTMLInputElement, { target: { value: 'audit' } });
    fireEvent.submit(form);
    fireEvent.submit(form);
    await new Promise((r) => setTimeout(r, 120));
    expect(writes.filter((w) => w.url.includes('/api/inventory/adjust'))).toHaveLength(1);
  });

  it('applying the stocktake twice sends one POST', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<AppProvider><InventoryPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /Physical Stocktake/ }));
    const input = await waitFor(() => { const i = document.querySelector('table input') as HTMLInputElement; expect(i).toBeTruthy(); return i; });
    fireEvent.change(input, { target: { value: '7' } });
    const btn = screen.getByRole('button', { name: /Apply Stocktake Counts/ });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 120));
    expect(writes.filter((w) => w.url.includes('/api/inventory/stocktake'))).toHaveLength(1);
  });
});

describe('Customers', () => {
  it('saving the new customer form twice sends one POST', async () => {
    setup();
    render(<AppProvider><CustomersPage /></AppProvider>);
    fireEvent.click(await screen.findByRole('button', { name: /Add Customer/ }));
    const form = document.querySelector('form') as HTMLFormElement;
    (Array.from(form.querySelectorAll('input[required]')) as HTMLInputElement[]).forEach((i) => fireEvent.change(i, { target: { value: 'x' } }));
    fireEvent.submit(form);
    fireEvent.submit(form);
    await new Promise((r) => setTimeout(r, 120));
    expect(writes.filter((w) => w.url.includes('/api/customers'))).toHaveLength(1);
  });

  it('a slow answer for an old search never replaces the newest search results', async () => {
    setup((url) => {
      if (!url.includes('/api/customers')) return null;
      if (url.includes('search=ab')) return delay(10, json(200, [{ id: 2, code: 'C2', name_en: 'Newest', phone: '1', loyalty_points: 0 }]));
      if (url.includes('search=a')) return delay(150, json(200, [{ id: 1, code: 'C1', name_en: 'Stale', phone: '1', loyalty_points: 0 }]));
      return Promise.resolve(json(200, []));
    });
    render(<AppProvider><CustomersPage /></AppProvider>);
    const box = (await screen.findAllByRole('textbox'))[0];
    fireEvent.change(box, { target: { value: 'a' } });
    await new Promise((r) => setTimeout(r, 20));
    fireEvent.change(box, { target: { value: 'ab' } });
    await screen.findByText('Newest');
    await new Promise((r) => setTimeout(r, 250));
    expect(screen.queryByText('Stale')).toBeNull();
    expect(screen.getByText('Newest')).toBeInTheDocument();
  });
});
