import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const mk = (id: number, q: number, n: string) => ({ id, medicine_id: id, branch_id: 1, batch_number: `B${id}`, quantity: q, expiry_date: '2027-01-01', medicine_name_en: n, medicine_name_ar: n, name_en: n, name_ar: n });
const OVERVIEW = { valuation: {}, batches: [mk(1, 10, 'Panadol'), mk(2, 4, 'Cataflam'), mk(3, 8, 'Augmentin')], reorder_suggestions: [], movements: [] };

let posts: any[];
async function open() {
  posts = [];
  localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); localStorage.setItem('pharmacore_token', 'tok');
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') { posts.push({ url, body: o?.body ? JSON.parse(String(o.body)) : null }); return Promise.resolve(json(200, { adjusted_count: 1 })); }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
  fireEvent.click(await screen.findByRole('button', { name: /Physical Stocktake/ }));
  await screen.findByLabelText(/Physical count: Panadol B1/);
}
const box = (n: string) => screen.getByLabelText(new RegExp(`Physical count: ${n}`)) as HTMLInputElement;
const apply = () => userEvent.click(screen.getByRole('button', { name: /Apply Stocktake Counts/ }));

describe('classic stocktake entry', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('reads Arabic digits as numbers and shows the difference', async () => {
    await open();
    await userEvent.type(box('Panadol'), '٧');
    expect(box('Panadol').value).toBe('7');
    expect(screen.getAllByText('-3').length).toBeGreaterThan(0);
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual([{ batch_id: 1, physical_quantity: 7, expected_quantity: 10, reason: 'Physical stocktake verification' }]);
  });

  it('sends the system quantity the screen showed, so stock that moved while counting is kept', async () => {
    await open();
    await userEvent.type(box('Cataflam'), '2'); // screen showed 4, shelf counted 2, 1 sold before apply
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    // without expected_quantity the server would take 2 as absolute and the sale would be undone
    expect(posts[0].body).toEqual([{ batch_id: 2, physical_quantity: 2, expected_quantity: 4, reason: 'Physical stocktake verification' }]);
  });

  it('refuses a negative count instead of silently making it zero', async () => {
    await open();
    await userEvent.type(box('Panadol'), '-3');
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be negative');
    await apply();
    expect(posts).toHaveLength(0);
  });

  it('refuses decimals and text, and names the row', async () => {
    await open();
    await userEvent.type(box('Panadol'), '2.5');
    await userEvent.type(box('Cataflam'), 'abc');
    const alerts = await screen.findAllByRole('alert');
    expect(alerts.map((a) => a.textContent).join(' ')).toMatch(/whole number/);
    expect(alerts.map((a) => a.textContent).join(' ')).toMatch(/Type a number/);
    expect(box('Panadol')).toHaveAttribute('aria-invalid', 'true');
    await apply();
    expect(posts).toHaveLength(0);
  });

  it('sends only batches that differ from the system and skips blanks', async () => {
    await open();
    await userEvent.type(box('Panadol'), '10'); // same as system
    await userEvent.type(box('Cataflam'), '0');
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.map((i: any) => [i.batch_id, i.physical_quantity])).toEqual([[2, 0]]);
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('set to zero'));
  });

  it('sends the system quantity the screen showed, so a sale made while counting is kept', async () => {
    await open();
    await userEvent.type(box('Cataflam'), '3'); // counted 3, screen showed 4
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    // expected_quantity lets the backend set counted + (system now - shown) instead of clobbering later movements
    expect(posts[0].body).toEqual([{ batch_id: 2, physical_quantity: 3, expected_quantity: 4, reason: 'Physical stocktake verification' }]);
  });

  it('does nothing and says so when every count matches the system', async () => {
    await open();
    await userEvent.type(box('Panadol'), '10');
    await apply();
    expect(posts).toHaveLength(0);
    expect(await screen.findByText(/matches the system/)).toBeInTheDocument();
  });

  it('does not post when the user declines the confirmation', async () => {
    await open();
    (window.confirm as any).mockReturnValue(false);
    await userEvent.type(box('Panadol'), '3');
    await apply();
    expect(posts).toHaveLength(0);
  });

  it('moves to the next row on Enter and selects its content', async () => {
    await open();
    await userEvent.type(box('Panadol'), '9{enter}');
    expect(document.activeElement).toBe(box('Cataflam'));
    await userEvent.type(box('Cataflam'), '3{arrowup}');
    expect(document.activeElement).toBe(box('Panadol'));
  });

  it('shows a running summary', async () => {
    await open();
    await userEvent.type(box('Panadol'), '12');
    await userEvent.type(box('Cataflam'), '1');
    const s = screen.getByTestId('count-summary');
    expect(s).toHaveTextContent('Counted: 2');
    expect(s).toHaveTextContent('With a difference: 2');
    expect(s).toHaveTextContent('Net units: -1');
  });
});
