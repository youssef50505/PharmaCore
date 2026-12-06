import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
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

const heldRow = (boxes: number) => ({
  id: 1, item_count: boxes, estimated_total: boxes * 30, created_at: '2026-11-30T10:00:00.000Z',
  created_by: { id: 1, en: 'Owner', ar: 'المدير' },
  items: [{ medicine_id: 10, quantity: boxes, unit: 'box' }],
});

/** The server the till talks to: one held cart that resumes with a notice on it, and the sale it would record. */
function stubServer(notices: any[]) {
  const server: { rows: any[]; sales: any[] } = { rows: [heldRow(1)], sales: [] };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [med(200)]));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [med(200)]));
    if (url.includes('/api/sales') && method === 'POST') {
      server.sales.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, { id: 77, invoice_number: 'INV-77', total_amount: 30, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST') {
        const row = server.rows[0];
        server.rows = [];
        return Promise.resolve(json(200, {
          held_invoice: row,
          sale_payload: {
            customer_id: null, discount_amount: 0, notes: '',
            items: row.items.map((i: any) => ({ medicine_id: i.medicine_id, quantity: i.quantity, unit: i.unit, unit_price: 30, discount_amount: 0 })),
          },
          estimate: { total: row.estimated_total },
          price_changes: [],
          stock: {},
          notices,
          needs_ack: !!notices.length,
        }));
      }
      return Promise.resolve(json(200, { count: server.rows.length, held_invoices: server.rows }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

async function resumeWithNotice(notices: any[]) {
  const server = stubServer(notices);
  const user = userEvent.setup();
  render(<AppProvider><POSPage /></AppProvider>);
  await user.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await screen.findByText(/Heldol 400/);
  return server;
}

const NOTICE = [{
  code: 'held_insurance_inactive',
  message_ar: 'التأمين مش سارٍ: الفاتورة هتتحسب بالسعر الكامل.',
  message_en: 'The insurance is not active: this invoice is charged at full price.',
}];

describe('a resumed cart that changed under the till', () => {
  it('will not sell from the Complete button until the notice is acknowledged', async () => {
    const server = await resumeWithNotice(NOTICE);
    const button = screen.getByRole('button', { name: /Complete sale/i });
    await userEvent.setup().click(button);
    expect(server.sales).toHaveLength(0);
  });

  it('sells from the Complete button once the notice is acknowledged', async () => {
    const server = await resumeWithNotice(NOTICE);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Confirm: continue at this price/i }));
    await user.click(screen.getByRole('button', { name: /Complete sale/i }));
    expect(server.sales).toHaveLength(1);
  });
});
