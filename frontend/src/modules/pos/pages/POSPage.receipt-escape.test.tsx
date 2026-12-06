import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };
const MED = {
  id: 10, name_en: 'Panadol Extra', name_ar: 'بنادول إكسترا', brand_name: '', active_ingredient: '', barcode: '999', category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 50, selling_price: 68, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets: 400, requires_prescription: false,
  is_active: true, available_quantity: 20, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
};
const HELD = { id: 1, item_count: 1, estimated_total: 68, created_at: '2026-11-30T10:00:00.000Z', created_by: { id: 1, en: 'Owner', ar: 'المدير' }, items: [{ medicine_id: 10, quantity: 1, unit: 'box' }] };
const SOLD = { id: 88, invoice_number: 'INV-88', total_amount: 68, amount_paid: 68, payment_method: 'cash', created_at: '2026-12-06T10:00:00Z', items: [{ id: 1, medicine_id: 10, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', quantity: 1, unit: 'box', unit_price: 68, line_total: 68, returned_quantity: 0 }] };

/** Every keydown listener the app puts on window, so a press can be tied to whether one was attached. */
function trackKeydownListeners() {
  const live = new Set<any>();
  const add = window.addEventListener.bind(window);
  const remove = window.removeEventListener.bind(window);
  vi.spyOn(window, 'addEventListener').mockImplementation(((type: string, fn: any, opts?: any) => {
    if (type === 'keydown') live.add(fn);
    return add(type, fn, opts);
  }) as any);
  vi.spyOn(window, 'removeEventListener').mockImplementation(((type: string, fn: any, opts?: any) => {
    if (type === 'keydown') live.delete(fn);
    return remove(type, fn, opts);
  }) as any);
  return live;
}

function stub() {
  const server: { sales: any[] } = { sales: [] };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
    if (url.includes('/api/einvoice/')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/sales/') && url.includes('/return-preview')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/sales') && method === 'POST') {
      server.sales.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, SOLD));
    }
    if (url.includes('/api/sales')) return Promise.resolve(json(200, [SOLD]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, []));
    if (url.includes('/policies')) return Promise.resolve(json(200, []));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, []));
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST') {
        return Promise.resolve(json(200, {
          held_invoice: HELD,
          sale_payload: { customer_id: null, discount_amount: 0, notes: '', payment_method: 'cash', amount_paid: 68, items: [{ medicine_id: 10, quantity: 1, unit: 'box', unit_price: 68, discount_amount: 0 }] },
          estimate: { total: 68, customer_share: 68 }, price_changes: [],
          stock: [{ medicine_id: 10, name_en: 'Panadol Extra', name_ar: 'بنادول إكسترا', available_tablets: 400, needed_tablets: 20, ok: true }],
          notices: [], needs_ack: false,
        }));
      }
      return Promise.resolve(json(200, { count: 1, held_invoices: [HELD] }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

const receipt = () => screen.queryByRole('dialog', { name: /Sale receipt|إيصال البيع/ });

// #1512: Escape closes the receipt every time, including on the sale that was just completed, where the till is
// still loading data and re-rendering behind the dialog.
describe('Escape closes the sale receipt', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
  });

  it('closes the receipt that just came up from F9, with one listener attached while it is open', async () => {
    stub();
    const live = trackKeydownListeners();
    const user = userEvent.setup();
    render(<AppProvider><POSPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
    await user.click(await screen.findByRole('button', { name: 'Resume' }));
    await screen.findByText(/Panadol Extra/);
    // what the screen itself keeps on window, before any receipt is up
    const before = live.size;
    fireEvent.keyDown(window, { key: 'F9' });

    await waitFor(() => expect(receipt()).toBeInTheDocument());
    // the dialog is painted and its own effects have run: focus is on the print button
    expect(screen.getByTitle(/Print \(Enter\)/)).toHaveFocus();
    // the dialog adds exactly one window keydown listener while it is up - a missing one is a press that cannot
    // close it, and more than one is the re-registration churn leaking listeners
    expect(live.size).toBe(before + 1);

    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(receipt()).toBeNull());
    expect(live.size).toBe(before);
  });

  it('still closes while the post-sale loads are landing behind it', async () => {
    stub();
    trackKeydownListeners();
    const user = userEvent.setup();
    render(<AppProvider><POSPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
    await user.click(await screen.findByRole('button', { name: 'Resume' }));
    await screen.findByText(/Panadol Extra/);
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(receipt()).toBeInTheDocument());

    // the settings effect fires on [receiptSale] and the page re-renders: the dialog re-registers its listener
    await waitFor(() => expect(screen.getByTitle(/Print \(Enter\)/)).toHaveFocus());
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(receipt()).toBeNull());
  });

  it('closes on every one of 34 presses, each after a fresh open', async () => {
    stub();
    trackKeydownListeners();
    const user = userEvent.setup();
    render(<AppProvider><POSPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Sales History & Refunds/ }));

    let closed = 0;
    for (let i = 0; i < 34; i++) {
      const open = await screen.findAllByRole('button', { name: 'View / Print Receipt' });
      await user.click(open[0]);
      await waitFor(() => expect(receipt()).toBeInTheDocument());
      fireEvent.keyDown(window, { key: 'Escape' });
      await waitFor(() => expect(receipt()).toBeNull());
      closed++;
    }
    expect(closed).toBe(34);
  });
});
