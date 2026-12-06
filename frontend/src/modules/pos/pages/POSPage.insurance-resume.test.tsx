import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Covered 500', name_ar: 'كوفرد', brand_name: '', active_ingredient: '', barcode: '999', category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 50, selling_price: 68, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets: 400, requires_prescription: false,
  is_active: true, available_quantity: 20, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
};

const POLICY = { id: 2, company_id: 1, company_name_en: 'MedLife', company_name_ar: 'ميدلايف', member_no: 'ML-77', coverage_pct: 40, per_invoice_limit: null, valid_from: null, valid_to: null, is_active: true };
const COMPANY = { id: 1, name_en: 'MedLife', name_ar: 'ميدلايف', default_coverage_pct: 80, is_active: true };

/** One insured cart parked on the server, resumed once. */
const HELD = { id: 1, item_count: 2, estimated_total: 136, created_at: '2026-11-30T10:00:00.000Z', created_by: { id: 1, en: 'Owner', ar: 'المدير' }, items: [{ medicine_id: 10, quantity: 2, unit: 'box' }] };

function stub() {
  const server: { rows: any[]; sales: any[] } = { rows: [HELD], sales: [] };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/sales/line-price')) {
      return Promise.resolve(linePriceAnswer(url, [MED]));
    }
    if (url.includes('/api/sales') && method === 'POST') {
      server.sales.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, { id: 88, invoice_number: 'INV-88', total_amount: 136, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [COMPANY]));
    if (url.includes('/policies')) return Promise.resolve(json(200, [POLICY]));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, []));
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST') {
        const row = server.rows[0];
        server.rows = [];
        return Promise.resolve(json(200, {
          held_invoice: row,
          sale_payload: {
            customer_id: 5, discount_amount: 0, notes: '', insurance_policy_id: 2, payment_method: 'cash',
            amount_paid: 81.6, customer_address: '12 Nile Street',
            items: [{ medicine_id: 10, quantity: 2, unit: 'box', unit_price: 68, discount_amount: 0 }],
          },
          estimate: { total: 136, customer_share: 81.6 },
          price_changes: [],
          stock: [{ medicine_id: 10, name_en: 'Covered 500', name_ar: 'كوفرد', available_tablets: 400, needed_tablets: 40, ok: true }],
          notices: [], needs_ack: false,
        }));
      }
      if (method === 'POST') return Promise.resolve(json(200, { ...HELD, id: 9 }));
      return Promise.resolve(json(200, { count: server.rows.length, held_invoices: server.rows }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

describe('POS resumed insured cart', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('TC-POS-HELD-15 a resumed insured cart keeps its policy, and the sale still bills the insurer', async () => {
    const server = stub();
    const user = userEvent.setup();
    render(<AppProvider><POSPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
    await user.click(await screen.findByRole('button', { name: 'Resume' }));
    await screen.findByText(/Covered 500/);
    // the policy list loads after the cart comes back: the insurer the customer was promised must still be chosen
    await waitFor(() => {
      const sel = screen.getByLabelText('Insurance policy') as HTMLSelectElement;
      expect(sel.value).toBe('2');
    });
    // and the till quotes the customer his share, not the whole invoice
    await waitFor(() => expect(screen.getByText(/Customer pays/).parentElement?.textContent).toMatch(/81\.60/));
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
    expect(server.sales[0].insurance_policy_id).toBe(2);
  });
});
