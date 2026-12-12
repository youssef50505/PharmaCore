import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

// #1412: the shop prices from the batch (pricing_policy=batch_price). The shelf label says 25; the server will
// charge 30. Before this, the till showed 25, sent 25 and the sale was refused with price_changed - so the
// medicine could not be sold from the till at all.

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Batchol 500', name_ar: 'باتشول', brand_name: '', active_ingredient: '', barcode: '555', category: 'x',
  manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 25,
  margin_percent: 25, min_stock: 0, storage_requirements: '', image_url: '', strips_per_box: 1, tablets_per_strip: 1,
  available_tablets: 400, requires_prescription: false, is_active: true, available_quantity: 20, expired_quantity: 0,
  is_low_stock: false, nearest_expiry: '2028-01-01', nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false,
  batches: [],
};

const BATCH_BOX_PRICE = 30;

function stubServer() {
  const server: { prices: string[]; sales: any[] } = { prices: [], sales: [] };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: any) => {
      const method = (init?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/sales/line-price')) {
        server.prices.push(url);
        const params = new URL(url, 'http://till.local').searchParams;
        const quantity = Number(params.get('quantity') || 0);
        const unit = params.get('unit') || 'box';
        const unitPrice = unit === 'box' ? BATCH_BOX_PRICE : unit === 'strip' ? 15 : 1.5;
        // the answer names the branch it priced for: the till refuses a quote from another branch (#2640)
        const branch_id = Number(params.get('branch_id'));
        return Promise.resolve(json(200, { unit_price: unitPrice, line_total: Math.round(unitPrice * quantity * 100) / 100, branch_id }));
      }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/sales') && method === 'POST') {
        server.sales.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { id: 91, invoice_number: 'INV-91', total_amount: 30, items: [] }));
      }
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    })
  );
  return server;
}

const renderPOS = async () => {
  render(
    <AppProvider>
      <POSPage />
    </AppProvider>
  );
  await screen.findByRole('button', { name: /فاتورة جديدة/ });
};

const addOneBox = async () => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: '555' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByLabelText(/باتشول - العلب/);
};

describe('the till shows the price the server will charge', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows the batch price, and the sale posts that price instead of the shelf label', async () => {
    const server = stubServer();
    await renderPOS();
    await addOneBox();

    // the line carries the server's 30.00, never the catalogue 25.00
    // the line and the totals both carry the server's 30.00 (Arabic-Indic digits), and the shelf's 25.00 is gone
    expect((await screen.findAllByText(/٣٠٫٠٠/)).length).toBeGreaterThan(0);
    expect(screen.queryAllByText(/٢٥٫٠٠/)).toHaveLength(0);
    expect(server.prices.some((u) => u.includes('medicine_id=10') && u.includes('quantity=1') && u.includes('unit=box'))).toBe(true);

    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
    // the line price that goes on the wire is the server's own 30, so the sale posts without a price_changed refusal
    expect(server.sales[0].items[0].unit_price).toBe(30);
  });

  it('asks again when the quantity changes, so a stale price never sits on a changed line', async () => {
    const server = stubServer();
    await renderPOS();
    await addOneBox();
    await screen.findAllByText(/٣٠٫٠٠/);
    const askedOnce = server.prices.length;

    const boxCell = await screen.findByLabelText(/باتشول - العلب/);
    fireEvent.change(boxCell, { target: { value: '2' } });

    // the line is re-priced from the server at the new quantity: 2 boxes at 30 is 60
    expect((await screen.findAllByText(/٦٠٫٠٠/)).length).toBeGreaterThan(0);
    expect(server.prices.length).toBeGreaterThan(askedOnce);
    expect(server.prices.some((u) => u.includes('quantity=2'))).toBe(true);
  });
});

// The clients lane saw this file hang when it slowed the line-price answer. What the till does with a slow answer is
// the till's own contract: the line is on the screen at once, F9 refuses to ring a guess and says what it is waiting
// for, and the sale goes through when the price lands. A screen that waits on the price with nothing to say is the
// failure this test is here to catch - it would sit until vitest times it out.
function stubSlowPriceServer(delayMs: number) {
  const server: { prices: number; sales: any[] } = { prices: 0, sales: [] };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: any) => {
      const method = (init?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/sales/line-price')) {
        server.prices += 1;
        // the answer names the branch it priced for: a quote for another branch is refused, so a slow answer without
        // one would never land on the line and this test would be measuring the wrong thing (#2640)
        const branch_id = Number(new URL(url, 'http://till.local').searchParams.get('branch_id'));
        return new Promise((resolve) => setTimeout(() => resolve(json(200, { unit_price: BATCH_BOX_PRICE, line_total: BATCH_BOX_PRICE, branch_id })), delayMs));
      }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/sales') && method === 'POST') {
        server.sales.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { id: 92, invoice_number: 'INV-92', total_amount: BATCH_BOX_PRICE, items: [] }));
      }
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    })
  );
  return server;
}

describe('a slow line price never leaves the till dead', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('keeps the line on the screen, says what it is waiting for, and rings the sale when the price lands', async () => {
    const server = stubSlowPriceServer(500);
    await renderPOS();
    await addOneBox();

    // the line is on the till while the server is still pricing it, so the cashier can keep working
    expect(screen.getByLabelText(/باتشول - العلب/)).toBeTruthy();
    expect(server.prices).toBeGreaterThan(0);

    // F9 does not hang on the answer and does not ring a guess: it says what it is waiting for
    fireEvent.keyDown(window, { key: 'F9' });
    expect(await screen.findByText(/الأسعار لسه بتتأكد من السيرفر/)).toBeTruthy();
    expect(server.sales).toHaveLength(0);

    // the answer lands, the line carries the server's price, and the same key rings the sale
    expect((await screen.findAllByText(/٣٠٫٠٠/)).length).toBeGreaterThan(0);
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
  });
});
