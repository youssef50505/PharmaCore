import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

// #2210: the shop's rate is only known once its settings have loaded. A till that states a hard-coded zero against a
// 14% shop is refused, so a settings load that failed would stop every sale at the counter. The field goes on the wire
// only when the rate is known; when it is not, the server charges the shop's rate and the sale goes through.

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Taxol 500', name_ar: 'تاكسول', brand_name: '', active_ingredient: '', barcode: '777', category: 'x',
  manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 60, selling_price: 100,
  margin_percent: 40, min_stock: 0, storage_requirements: '', image_url: '', strips_per_box: 1, tablets_per_strip: 1,
  available_tablets: 400, requires_prescription: false, is_active: true, available_quantity: 20, expired_quantity: 0,
  is_low_stock: false, nearest_expiry: '2028-01-01', nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false,
  batches: [],
};

const SHOP_RATE = 14;

// The server as it really answers: a sale that states a rate the 14% shop does not charge is refused; one that leaves
// the field out is charged the shop's rate and comes back at 114.00.
function stubServer(settings: Record<string, string>) {
  const server: { sales: any[] } = { sales: [] };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: any) => {
      const method = (init?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/sales/line-price')) {
        const params = new URL(url, 'http://till.local').searchParams;
        const quantity = Number(params.get('quantity') || 0);
        const branch_id = Number(new URL(url, 'http://till.local').searchParams.get('branch_id'));
        return Promise.resolve(json(200, { unit_price: 100, line_total: 100 * quantity, branch_id }));
      }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/sales') && method === 'POST') {
        const body = JSON.parse(String(init.body));
        server.sales.push(body);
        if ('tax_rate' in body && Number(body.tax_rate) !== SHOP_RATE) {
          return Promise.resolve(json(422, {
            detail: 'The shop charges 14% and this sale states 0%. Leave the rate out to charge the shop\'s 14%.',
            code: 'tax_rate_missing',
            request_id: 'test',
          }));
        }
        return Promise.resolve(json(200, { id: 91, invoice_number: 'INV-91', total_amount: 114, items: [] }));
      }
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, settings));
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
  fireEvent.change(input, { target: { value: '777' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByLabelText(/تاكسول - العلب/);
};

describe('the till states the shop rate only when it knows it', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('leaves the rate out when the shop settings have not loaded, and the sale still goes through', async () => {
    const server = stubServer({});   // settings failed to load: the till does not know the rate
    await renderPOS();
    await addOneBox();

    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));

    // no field at all: not a zero, which on a rated shop is a refusal the cashier cannot get past
    expect('tax_rate' in server.sales[0]).toBe(false);
    // the server charged the shop's rate: the cart is gone, so the sale was accepted rather than refused
    await waitFor(() => expect(screen.queryByLabelText(/تاكسول - العلب/)).toBeNull());
  });

  it('states the shop rate when the settings carry it', async () => {
    const server = stubServer({ tax_rate: String(SHOP_RATE) });
    await renderPOS();
    await addOneBox();

    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));

    expect(server.sales[0].tax_rate).toBe(SHOP_RATE);
    await waitFor(() => expect(screen.queryByLabelText(/تاكسول - العلب/)).toBeNull());
  });
});
