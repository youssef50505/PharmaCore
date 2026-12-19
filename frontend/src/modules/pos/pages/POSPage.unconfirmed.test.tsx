import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

/**
 * The one path that turns a sale into two: the answer never arrives, the cashier changes the cart, and sends again.
 * A changed basket is a new Idempotency-Key, so the server cannot tell that retry from a second sale.
 *
 * So a sale whose answer never arrived freezes the register and asks one question, with the figures the cashier needs
 * to answer it. "It went through" opens a fresh invoice; "it did not" sends the same request under the same key, which
 * the server either records (it never landed) or replays (it did). This file pins that whole conversation.
 */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (id: number, name: string, barcode: string): MedicineItem => ({
  id, name_en: name, name_ar: name, brand_name: '', active_ingredient: '', barcode, category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets: 200, requires_prescription: false,
  is_active: true, available_quantity: 10, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
} as MedicineItem);

const MED = med(10, 'Ibuprofen', '111');
const MED2 = med(11, 'Augmentin', '222');

/** The server. `dropFirst` sales never answer (the sale may have been saved - that is the case under test);
 *  `refuseWith` answers a refusal instead of a sale. */
function stubServer(opts: { dropFirst?: number; refuseWith?: { status: number; code: string } } = {}) {
  const keys: string[] = [];
  const bodies: string[] = [];
  const priced: string[] = [];
  let posts = 0;
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) { priced.push(url); return Promise.resolve(linePriceAnswer(url, [MED, MED2])); }
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED, MED2]));
    if (url.includes('/api/sales') && method === 'POST') {
      posts += 1;
      keys.push(String((init.headers as Record<string, string>)['Idempotency-Key']));
      bodies.push(String(init.body || ''));
      if (opts.refuseWith) return Promise.resolve(json(opts.refuseWith.status, { code: opts.refuseWith.code, detail: opts.refuseWith.code, detail_ar: 'مفيش مخزون كفاية.' }));
      if (posts <= (opts.dropFirst || 0)) return Promise.reject(new TypeError('Failed to fetch'));
      return Promise.resolve(json(200, { id: 77, invoice_number: 'INV-77', total_amount: 30, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return { keys, bodies, priced };
}

const renderPOS = async () => {
  render(<AppProvider><POSPage /></AppProvider>);
  // more than one control carries that label once a cart exists, and which one is first is not the point here
  await screen.findAllByRole('button', { name: /فاتورة جديدة/ });
};

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

/** Ring the sale until the request actually leaves: F9 is refused while the line price is still on its way. */
const complete = async (server: { keys: string[]; priced: string[] }, expectedKeys: number) => {
  await waitFor(() => expect(server.priced.length).toBeGreaterThan(0));
  for (let attempt = 0; attempt < 40 && server.keys.length < expectedKeys; attempt += 1) {
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 50));
  }
  expect(server.keys).toHaveLength(expectedKeys);
};

describe('a sale whose answer never arrived freezes the cart and asks one question', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('freezes the register, shows the figures, and refuses to send anything else', async () => {
    const server = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete(server, 1);

    const banner = await screen.findByTestId('pos-unconfirmed-sale');
    expect(banner).toHaveTextContent(/ممكن تكون اتسجلت/);
    // the figures the cashier matches against the day's list
    expect(await screen.findByTestId('pos-unconfirmed-figures')).toHaveTextContent(/صنف/);
    // the register cannot take input: no quantity, no discount, no paid box, no scan
    await waitFor(() => expect(screen.getByTestId('pos-register-body')).toHaveAttribute('inert'));
    // and the sale key cannot fire again: nothing leaves the till while the question is open
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 120));
    expect(server.keys).toHaveLength(1);
  });

  it('"it did not" sends the same request under the same key and shows the invoice', async () => {
    const server = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete(server, 1);
    const firstBody = server.bodies[0];

    fireEvent.click(await screen.findByTestId('unconfirmed-not-recorded'));

    await waitFor(() => expect(server.keys).toHaveLength(2));
    expect(server.keys[1]).toBe(server.keys[0]); // the same key: the server replays if it already has it
    expect(server.bodies[1]).toBe(firstBody);    // the same body: the same sale, not a re-typed one
    // the invoice the server answered with is on the screen, and the question is closed
    await waitFor(() => expect(screen.queryByTestId('pos-unconfirmed-sale')).toBeNull());
    expect(screen.getAllByText(/INV-77/).length).toBeGreaterThan(0);
  });

  it('"it went through" clears the question and the next basket is a new sale', async () => {
    const server = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete(server, 1);
    fireEvent.click(await screen.findByTestId('unconfirmed-landed'));
    await waitFor(() => expect(screen.queryByTestId('pos-unconfirmed-sale')).toBeNull());

    await scan('222');
    await complete(server, 2);
    expect(server.keys[1]).not.toBe(server.keys[0]);
  });

  it('a refusal is not an unknown outcome: the cart stays editable', async () => {
    const server = stubServer({ refuseWith: { status: 422, code: 'stock_insufficient' } });
    await renderPOS();
    await scan('111');
    await complete(server, 1);
    // the refusal is answered by the till's own sentence for that code; what matters is that nothing is frozen
    await waitFor(() => expect(screen.getByTestId('pos-register-body')).not.toHaveAttribute('inert'));
    expect(screen.queryByTestId('pos-unconfirmed-sale')).toBeNull();
    expect(screen.getByTestId('pos-register-body')).not.toHaveAttribute('inert');
  });

  it('a reload keeps the question open instead of handing back an editable cart that may be a sale', async () => {
    const server = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete(server, 1);
    await screen.findByTestId('pos-unconfirmed-sale');

    cleanup();
    await renderPOS();
    expect(await screen.findByTestId('pos-unconfirmed-sale')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('pos-register-body')).toHaveAttribute('inert'));
    expect(server.keys).toHaveLength(1);
  });
});
