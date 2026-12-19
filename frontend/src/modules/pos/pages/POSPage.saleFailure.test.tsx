import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (available_tablets: number, selling_price = 30) => ({
  id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', brand_name: '', active_ingredient: '', barcode: '123', category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets, requires_prescription: false,
  is_active: true, available_quantity: Math.floor(available_tablets / 20), expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
});

/** One cart parked on the server, as `GET /api/held-invoices` returns it. */
const heldRow = (boxes: number) => ({
  id: 1, item_count: boxes, estimated_total: boxes * 30, created_at: '2026-11-30T10:00:00.000Z',
  created_by: { id: 1, en: 'Owner', ar: 'المدير' },
  items: [{ medicine_id: 10, quantity: boxes, unit: 'box' }],
});

/** The server the till talks to: one held cart, resumable once, optionally failing to list. */
function stubServer(opts: { available: number; boxes: number; listStatus?: number; payload?: any; priceChanges?: any[]; repricedTo?: number; resumeStatus?: number; stock?: any[]; notices?: any[] }) {
  const server: { rows: any[]; held: any[]; medicineReads: number; sales: any[]; saleKeys: string[]; failSales: 'no' | 'network' | 'answered' } = {
    rows: opts.listStatus ? [] : [heldRow(opts.boxes)], held: [], medicineReads: 0, sales: [], saleKeys: [], failSales: 'no',
  };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) {
      server.medicineReads += 1;
      // the till loads the catalogue at page start; a cart that waited through a price change must show the new one
      return Promise.resolve(json(200, [med(opts.available, server.medicineReads === 1 ? 30 : (opts.repricedTo || 30))]));
    }
    if (url.includes('/api/sales/line-price')) {
      // the till prices every line from the server: answer with the catalogue price it is showing
      return Promise.resolve(linePriceAnswer(url, [med(opts.available, server.medicineReads === 1 ? 30 : (opts.repricedTo || 30))]));
    }
    if (url.includes('/api/sales') && method === 'POST') {
      if (server.failSales === 'network') {
        // what the browser gives the app when the server cannot be reached at all: no HTTP answer, no status
        return Promise.reject(new TypeError('Failed to fetch'));
      }
      if (server.failSales === 'answered') {
        // the server answered, and the sale did not go through: nothing was recorded, so the cart can go again
        return Promise.resolve(json(422, { detail: 'Not enough stock on the shelf', code: 'insufficient_stock', maybe_recorded: false }));
      }
      server.saleKeys.push(String(init?.headers?.['Idempotency-Key'] || ''));
      server.sales.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, { id: 77, invoice_number: 'INV-77', total_amount: 30, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST' && opts.resumeStatus) {
        // the cart is already gone: another till resumed it between this till's list read and this tap
        server.rows = [];
        return Promise.resolve(json(opts.resumeStatus, { detail: 'This held invoice was already decided by another till.', code: 'held_invoice_decided' }));
      }
      if (url.includes('/resume') && method === 'POST') {
        const row = server.rows[0];
        server.rows = server.rows.filter((r) => r.id !== row.id);
        return Promise.resolve(json(200, {
          held_invoice: row,
          sale_payload: {
            customer_id: null, discount_amount: 0, notes: '',
            ...(opts.payload || {}),
            items: row.items.map((i: any) => ({ medicine_id: i.medicine_id, quantity: i.quantity, unit: i.unit, unit_price: 30, discount_amount: 0 })),
          },
          estimate: { total: row.estimated_total },
          price_changes: opts.priceChanges || [],
          stock: opts.stock || {},
          notices: opts.notices || [],
          needs_ack: !!opts.notices,
        }));
      }
      if (method === 'POST') {
        server.held.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { ...heldRow(opts.boxes), id: 9 }));
      }
      if (opts.listStatus) return Promise.resolve(json(opts.listStatus, { detail: 'held list unavailable' }));
      return Promise.resolve(json(200, { count: server.rows.length, held_invoices: server.rows }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

async function openHeldAndResume(opts: { available: number; boxes: number; listStatus?: number; payload?: any; priceChanges?: any[]; repricedTo?: number; stock?: any[]; notices?: any[]; ar?: boolean }) {
  const server = stubServer(opts);
  const user = userEvent.setup();
  render(<AppProvider><POSPage /></AppProvider>);
  // a failed list read leaves the toggle at zero: the panel still has to say why it is empty
  const toggle = opts.ar ? /فواتير معلّقة/ : (opts.listStatus ? /Held \(0\)/ : /Held \(1\)/);
  await user.click(await screen.findByRole('button', { name: toggle }));
  if (!opts.listStatus) await user.click(await screen.findByRole('button', { name: opts.ar ? 'استكمال' : 'Resume' }));
  return server;
}

// A sale that did not go through is the message of the day that must not be missed: a cashier is looking at the
// customer or at the drawer, not at the corner of the screen. Two answers, two states, both standing:
// an answer that never arrived freezes the cart and asks one question (UnconfirmedSaleBanner, which has its own
// tests); an answer that came back and refused the sale leaves a bar with the reason, a retry and a dismiss.
describe('POS sale that did not go through', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('an answer that never arrived is the frozen-cart question, not a toast and not a second banner', async () => {
    const server = await openHeldAndResume({ available: 200, boxes: 1 });
    await screen.findByText(/Heldol 400/);
    server.failSales = 'network';

    fireEvent.keyDown(window, { key: 'F9' });

    expect(await screen.findByTestId('pos-unconfirmed-sale')).toBeInTheDocument();
    // one question at a time: the refused-sale bar would only repeat what the banner already says
    expect(screen.queryByTestId('pos-sale-failure')).toBeNull();
    expect(screen.getByText(/Heldol 400/)).toBeInTheDocument();
  }, 20_000);

  it('a refusal the server sent back stays on the screen with its reason, past any toast', async () => {
    const server = await openHeldAndResume({ available: 200, boxes: 1 });
    await screen.findByText(/Heldol 400/);
    server.failSales = 'answered';

    fireEvent.keyDown(window, { key: 'F9' });

    const card = await screen.findByTestId('pos-sale-failure');
    expect(card.textContent).toContain('Not enough stock on the shelf');
    expect(card.textContent).toContain('The invoice was not saved');
    // a toast is gone long before this; the message must not be
    await new Promise((resolve) => setTimeout(resolve, 10_000));
    expect(screen.getByTestId('pos-sale-failure')).toBeInTheDocument();
    // and the line is still in the cart, so nothing was lost while it waited
    expect(screen.getByText(/Heldol 400/)).toBeInTheDocument();
  }, 25_000);

  it('clears the message when the retry succeeds, and sells once', async () => {
    const server = await openHeldAndResume({ available: 200, boxes: 1 });
    await screen.findByText(/Heldol 400/);
    server.failSales = 'answered';
    fireEvent.keyDown(window, { key: 'F9' });
    await screen.findByTestId('pos-sale-failure');

    server.failSales = 'no';
    fireEvent.click(screen.getByTestId('pos-sale-failure-retry'));

    await waitFor(() => expect(screen.queryByTestId('pos-sale-failure')).toBeNull());
    expect(server.sales).toHaveLength(1);
    // the retry is the same basket: the same key, so a server that did record the first attempt hands back that
    // invoice instead of making a second sale
    expect(server.saleKeys[0]).toMatch(/^pos-[0-9a-f]+-[0-9a-f]+$/);
  }, 20_000);

  it('can be dismissed without selling anything', async () => {
    const server = await openHeldAndResume({ available: 200, boxes: 1 });
    await screen.findByText(/Heldol 400/);
    server.failSales = 'answered';
    fireEvent.keyDown(window, { key: 'F9' });
    await screen.findByTestId('pos-sale-failure');

    fireEvent.click(screen.getByTestId('pos-sale-failure-dismiss'));
    await waitFor(() => expect(screen.queryByTestId('pos-sale-failure')).toBeNull());
    expect(server.sales).toHaveLength(0);
    expect(screen.getByText(/Heldol 400/)).toBeInTheDocument();
  }, 20_000);
});
