import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Panadol 500', name_ar: 'بنادول', brand_name: '', active_ingredient: '', barcode: '555', category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets: 200, requires_prescription: false,
  is_active: true, available_quantity: 10, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
};

// F9 then F6 before the sale answers: the cart on the screen is the cart being sold, so nothing may be parked. A held
// row left behind is a cart that can be resumed and sold again, with the stock already taken by the first sale.
describe('F6 while a sale is in flight', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('parks nothing while the sale is on the wire', async () => {
    let release: (v: unknown) => void = () => {};
    const saleGate = new Promise((r) => { release = r; });
    const server: { held: any[]; sales: number } = { held: [], sales: 0 };
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      const method = (init?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
      if (url.includes('/api/customers/recent')) return Promise.resolve(json(200, []));
      if (url.includes('/api/customers')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/sales') && method === 'POST') {
        server.sales += 1;
        return saleGate.then(() => json(200, { id: 91, invoice_number: 'INV-91', total_amount: 30, items: [] }));
      }
      if (url.includes('/api/held-invoices') && method === 'POST') {
        server.held.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { id: 1, item_count: 1, estimated_total: 30, items: [] }));
      }
      if (url.includes('/api/held-invoices')) return Promise.resolve(json(200, { count: server.held.length, held_invoices: server.held }));
      return Promise.resolve(json(200, []));
    }));

    render(<AppProvider><POSPage /></AppProvider>);
    fireEvent.keyDown(window, { key: '/' });
    const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
    fireEvent.change(input, { target: { value: '555' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await screen.findByLabelText(/Panadol 500 - boxes/i);

    fireEvent.keyDown(window, { key: 'F9' }); // the sale is on the wire
    fireEvent.keyDown(window, { key: 'F6' }); // and the cashier's hand slips on the next key
    await waitFor(() => expect(server.sales).toBe(1));
    await new Promise((r) => setTimeout(r, 60));

    // exactly one sale, zero held invoices
    expect(server.sales).toBe(1);
    expect(server.held).toHaveLength(0);

    release(null);
    await waitFor(() => expect(screen.getByText(/Invoice items \(0\)|أصناف الفاتورة \(٠\)/)).toBeInTheDocument());
  });
});
