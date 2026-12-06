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

/** The server: every POST /api/sales records the key it was sent, and the first `dropFirst` of them never answer
 *  (the sale may well have been saved - that is the case these tests are about). */
function stubServer(opts: { dropFirst?: number } = {}) {
  const keys: string[] = [];
  let posts = 0;
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED, MED2]));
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
  return keys;
}

const renderPOS = async () => {
  render(<AppProvider><POSPage /></AppProvider>);
  await screen.findByRole('button', { name: /فاتورة جديدة/ });
};

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

// F9 now waits for the server's price for the line (the till does not ring up an unconfirmed figure), so the
// test waits for the row to stop showing the pending mark before pressing it - the same thing a cashier sees.
const complete = async () => {
  await waitFor(() => expect(screen.queryAllByText('…')).toHaveLength(0));
  fireEvent.keyDown(window, { key: 'F9' });
};

describe('the till\'s Idempotency-Key follows the basket', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('a changed basket gets a new key, so a used key never refuses a different sale for good', async () => {
    const keys = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete();
    // the sale may have been saved and the answer lost: the cart stays, and the till is told to check the list
    await screen.findByText(/Cannot reach the server|مشكلة في الاتصال/);
    await waitFor(() => expect(keys).toHaveLength(1));

    // the pharmacist checks the list, sees the invoice, clears the cart and rings a different basket
    await scan('222');
    await complete();
    await waitFor(() => expect(keys).toHaveLength(2));
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('a reload keeps the key of the basket it restores, so the same basket replays instead of selling twice', async () => {
    const keys = stubServer({ dropFirst: 1 });
    await renderPOS();
    await scan('111');
    await complete();
    await screen.findByText(/Cannot reach the server|مشكلة في الاتصال/);
    await waitFor(() => expect(keys).toHaveLength(1));

    // the window closes and reopens: the draft comes back looking unsent
    cleanup();
    await renderPOS();
    await screen.findByLabelText(/Ibuprofen - الشرائط/);
    await complete();
    await waitFor(() => expect(keys).toHaveLength(2));
    // the server has seen this key before, so it answers with the sale it already recorded instead of a second one
    expect(keys[1]).toBe(keys[0]);
  });
});
