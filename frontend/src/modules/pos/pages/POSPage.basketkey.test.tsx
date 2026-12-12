import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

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

/** The server: every POST /api/sales records the key it was sent, the first `dropFirst` of them never answer
 *  (the sale may well have been saved - that is the case these tests are about), and every line-price call is
 *  counted, so a test can wait for the price the till asked for instead of guessing when the answer arrives. */
function stubServer(opts: { dropFirst?: number } = {}) {
  const keys: string[] = [];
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
      if (posts <= (opts.dropFirst || 0)) return Promise.reject(new TypeError('Failed to fetch'));
      return Promise.resolve(json(200, { id: 77, invoice_number: 'INV-77', total_amount: 30, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return { keys, priced };
}

const renderPOS = async () => {
  render(<AppProvider><POSPage /></AppProvider>);
  await screen.findAllByRole('button', { name: /فاتورة جديدة/ });
};

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

// The till asks the server for the price of a line and refuses F9 until that answer is in, so a test cannot press
// F9 on a schedule of its own. Waiting for the pending mark was not enough: the mark is not on the first paint, so
// that wait passed before the price had even been asked for, F9 was refused, no sale ever left the till, and the
// test then failed looking for a network error that nothing had triggered. It passed alone and went red under load,
// because load is what widens that gap. This waits for the price answer, then rings the sale until the request
// actually leaves - the only signal that the price has settled and the sale is really on its way.
const complete = async (server: { keys: string[]; priced: string[] }, expectedKeys: number) => {
  // the price is the server's to give, so wait for the answer the stub actually sent
  await waitFor(() => expect(server.priced.length).toBeGreaterThan(0));
  // then ring the sale until the request leaves: F9 is refused while the price is still on its way, and the
  // request itself is the only signal that the price has settled. Firing the key outside waitFor matters - an
  // event fired inside it runs in the same act() queue the answer arrives through, and the two wait on each other.
  for (let attempt = 0; attempt < 40 && server.keys.length < expectedKeys; attempt += 1) {
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 50));
  }
  expect(server.keys).toHaveLength(expectedKeys);
};

describe('the till\'s Idempotency-Key follows the basket', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('a changed basket gets a new key, so a used key never refuses a different sale for good', async () => {
    const server = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete(server, 1);
    // the sale may have been saved and the answer lost: the cart is frozen and the till asks the one question it can
    await screen.findByText(/Cannot reach the server|مشكلة في الاتصال/);
    expect(server.keys).toHaveLength(1);
    await screen.findByTestId('pos-unconfirmed-sale');

    // the pharmacist checks the list, sees the invoice, answers the question, and rings a different basket
    fireEvent.click(await screen.findByTestId('unconfirmed-landed'));
    await waitFor(() => expect(screen.queryByTestId('pos-unconfirmed-sale')).toBeNull());
    await scan('222');
    await complete(server, 2);
    expect(server.keys[1]).not.toBe(server.keys[0]);
  });

  it('a reload keeps the key of the basket it restores, so the same basket replays instead of selling twice', async () => {
    const server = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete(server, 1);
    await screen.findByText(/Cannot reach the server|مشكلة في الاتصال/);
    expect(server.keys).toHaveLength(1);

    // the window closes and reopens: the draft comes back with the question still open, not as an unsent cart
    cleanup();
    await renderPOS();
    await screen.findByLabelText(/Ibuprofen - الشرائط/);
    // "it did not" re-sends the basket the draft restored, under the key the draft kept
    fireEvent.click(await screen.findByTestId('unconfirmed-not-recorded'));
    await waitFor(() => expect(server.keys).toHaveLength(2));
    // the server has seen this key before, so it answers with the sale it already recorded instead of a second one
    expect(server.keys[1]).toBe(server.keys[0]);
  });
});
