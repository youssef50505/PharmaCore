import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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

const CUSTOMER = { id: 4, code: '4', name_en: 'Mona', name_ar: 'منى', phone: '01001234567', address: '1 Nile St' };

/**
 * The till's server: a hold keeps whatever the till sent, and the resume hands the parked cart back the way the
 * server returns it (the stored payment fields beside the sale payload).
 */
function stubServer() {
  const server: { held: any[]; rows: any[]; sales: any[] } = { held: [], rows: [], sales: [] };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
    if (url.includes('/api/customers/recent')) return Promise.resolve(json(200, []));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [CUSTOMER]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/sales') && method === 'POST') {
      server.sales.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, { id: 91, invoice_number: 'INV-91', total_amount: 30, items: [] }));
    }
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST') {
        const stored = server.held[0];
        const row = server.rows[0];
        server.rows = [];
        return Promise.resolve(json(200, {
          held_invoice: {
            ...row,
            // what the cart was parked with, as the server stores it
            payment_method: stored.payment_method,
            amount_paid: stored.amount_paid,
            payments: stored.payments,
          },
          sale_payload: {
            ...stored,
            amount_paid: stored.payment_method === 'credit' ? stored.amount_paid : 30,
            payments: null,
            items: stored.items.map((i: any) => ({ ...i, unit_price: 30 })),
          },
          estimate: { total: 30 },
          price_changes: [],
          stock: [],
          notices: [],
          needs_ack: false,
        }));
      }
      if (method === 'POST') {
        const body = JSON.parse(String(init.body));
        server.held.push(body);
        server.rows = [{
          id: 1, item_count: 1, estimated_total: 30, created_at: '2026-11-30T10:00:00.000Z',
          created_by: { id: 1, en: 'Owner', ar: 'المدير' },
          items: body.items,
        }];
        return Promise.resolve(json(200, { ...server.rows[0] }));
      }
      return Promise.resolve(json(200, { count: server.rows.length, held_invoices: server.rows }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

async function addOneBox() {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: '555' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByLabelText(/Panadol 500 - boxes/i);
}

async function pickCustomer() {
  const input = await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
  await userEvent.type(input, 'Mona');
  await userEvent.click(await screen.findByText('Mona'));
}

async function resumeTheHeldCart() {
  await userEvent.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
  await userEvent.click(await screen.findByRole('button', { name: 'Resume' }));
}

describe('a parked cart keeps the money the cashier chose', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('parks a credit sale as credit, resumes it as credit, and the completed sale records the debt', async () => {
    const server = stubServer();
    render(<AppProvider><POSPage /></AppProvider>);
    await addOneBox();
    await pickCustomer();
    await userEvent.click(await screen.findByRole('button', { name: 'Credit' }));

    fireEvent.keyDown(window, { key: 'F6' });
    await waitFor(() => expect(server.held).toHaveLength(1));
    // the cart the customer agreed to pay later is parked as credit, not as cash
    expect(server.held[0].payment_method).toBe('credit');
    expect(server.held[0].customer_id).toBe(4);

    await resumeTheHeldCart();
    // the till comes back on the method the customer was told, not on Cash
    expect(await screen.findByTestId('credit-note')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
    // the sale that completes writes the debt: credit against the registered customer
    expect(server.sales[0].payment_method).toBe('credit');
    expect(server.sales[0].customer_id).toBe(4);
  });

  it('parks a card sale as card and the completed sale takes it as card', async () => {
    const server = stubServer();
    render(<AppProvider><POSPage /></AppProvider>);
    await addOneBox();
    await userEvent.click(await screen.findByRole('button', { name: 'Visa' }));

    fireEvent.keyDown(window, { key: 'F6' });
    await waitFor(() => expect(server.held).toHaveLength(1));
    expect(server.held[0].payment_method).toBe('card');

    await resumeTheHeldCart();
    await screen.findByLabelText(/Panadol 500 - boxes/i);
    // the cashier takes the card money at the counter: the resumed cart leaves the paid box for them, it does not
    // come back claiming the customer already paid
    const paid = document.querySelector<HTMLInputElement>('#pos-amount-paid');
    expect(paid).not.toBeNull();
    expect((paid as HTMLInputElement).value).toBe('');
    fireEvent.change(paid as HTMLInputElement, { target: { value: '30' } });
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
    expect(server.sales[0].payment_method).toBe('card');
  });
});
