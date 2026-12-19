import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

// #2395: after the server refuses a sale with price_changed, the till must not keep showing the price from before
// the refusal. It forgets what it was told, asks again for the cart it is holding, shows no figure while the answer
// is in flight (and keeps the sale blocked), and shows the figure it will send.

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 22, name_en: 'Batch Price Demo', name_ar: 'Batch Price Demo', brand_name: '', active_ingredient: '', barcode: '999', category: 'x',
  manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '20 Tablets', purchase_price: 50, selling_price: 68,
  margin_percent: 25, min_stock: 0, storage_requirements: '', image_url: '', strips_per_box: 1, tablets_per_strip: 1,
  available_tablets: 400, requires_prescription: false, is_active: true, available_quantity: 200, expired_quantity: 0,
  is_low_stock: false, nearest_expiry: '2028-01-01', nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false,
  batches: [],
};

type Server = {
  prices: string[];
  sales: any[];
  /** the price the server will charge a box right now */
  box: number;
  /** answers already asked for, held until the test releases them */
  hold: boolean;
  release: (() => void)[];
  refuseNextSale: boolean;
};

function stubServer(): Server {
  const s: Server = { prices: [], sales: [], box: 68, hold: false, release: [], refuseNextSale: true };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) {
      s.prices.push(url.replace('http://localhost', ''));
      const p = new URL(url, 'http://till.local').searchParams;
      const quantity = Number(p.get('quantity') || 0);
      const unit = p.get('unit') || 'box';
      const unitPrice = s.box;
      const branch_id = Number(p.get('branch_id'));
      const answer = json(200, { unit_price: unitPrice, line_total: Math.round(unitPrice * quantity * 100) / 100, branch_id });
      if (!s.hold) return Promise.resolve(answer);
      return new Promise((resolve) => s.release.push(() => resolve(answer)));
    }
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [{ ...MED, selling_price: s.box }]));
    if (url.includes('/api/sales') && method === 'POST') {
      s.sales.push(JSON.parse(String(init.body)));
      if (s.refuseNextSale) {
        s.refuseNextSale = false;
        s.box = 90; // the catalogue moved under the cart: this is what the refusal says
        return Promise.resolve(json(409, {
          code: 'price_changed',
          detail: 'Batch Price Demo: السعر اتغير من 68.00 لـ 90.00 جنيه. امسح السطر وضيفه تاني بالسعر الجديد.',
        }));
      }
      return Promise.resolve(json(200, { id: 91, invoice_number: 'INV-91', total_amount: 90, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return s;
}

const renderPOS = async () => {
  render(<AppProvider><POSPage /></AppProvider>);
  await screen.findByRole('button', { name: /فاتورة جديدة/ });
};

const addOneBox = async () => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: '999' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByLabelText(/Batch Price Demo - العلب/);
};

const submitButton = () => {
  const btn = screen.getAllByRole('button').find((b) => /إتمام البيع/.test(b.textContent || ''));
  if (!btn) throw new Error('the submit button is not on the screen');
  return btn as HTMLButtonElement;
};

const bodyText = () => (document.body.textContent || '').replace(/\s+/g, ' ');

describe('#2395 a price that moved under the cart', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('forgets the old price, asks again, and shows the figure it will send', async () => {
    const server = stubServer();
    await renderPOS();
    await addOneBox();

    // the line is priced by the server: 1 x 68.00
    await waitFor(() => expect(bodyText()).toContain('٦٨٫٠٠'));
    expect(server.prices.filter((u) => u.includes('quantity=1')).length).toBe(1);
    expect(submitButton().disabled).toBe(false);

    // the answer to the second ask is held, so the state between the refusal and the new price is visible
    server.hold = true;
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
    expect(server.sales[0].items).toEqual([{ medicine_id: 22, quantity: 1, discount_amount: 0, unit: 'box', unit_price: 68 }]);

    // the refusal moves the price to 90.00: the till asks again for the line it is holding ...
    await waitFor(() => expect(server.prices.filter((u) => u.includes('quantity=1')).length).toBe(2));
    // ... and until that answer lands it shows no figure and will not sell
    await waitFor(() => expect(bodyText()).toContain('…'));
    expect(submitButton().disabled).toBe(true);
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 50));
    expect(server.sales).toHaveLength(1);

    // the answer lands: 90.00 on the screen, and the sale that follows sends exactly that
    server.hold = false;
    server.release.splice(0).forEach((go) => go());
    await waitFor(() => expect(bodyText()).toContain('٩٠٫٠٠'));
    expect(bodyText()).not.toContain('٦٨٠٫٠٠');
    expect(submitButton().disabled).toBe(false);

    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(2));
    const sent = server.sales[1].items;
    expect(sent).toEqual([{ medicine_id: 22, quantity: 1, discount_amount: 0, unit: 'box', unit_price: 90 }]);
    // the figure on the screen is the figure on the wire, to the piastre
    expect(sent[0].unit_price * sent[0].quantity).toBe(90);
    await waitFor(() => expect(bodyText()).toContain('INV-91'));
  });

  it('shows no figure at all when the server answers with a part that does not multiply out', async () => {
    // the answer says 68.00 x 1 = 680.00: a total the till cannot derive from the answer's own parts
    const server = stubServer();
    const lying = vi.fn((url: string, init?: any) => {
      const method = (init?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/sales/line-price')) {
        server.prices.push(url);
        const b = Number(new URL(url, 'http://till.local').searchParams.get('branch_id'));
        return Promise.resolve(json(200, { unit_price: 68, line_total: 680, branch_id: b }));
      }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/sales') && method === 'POST') {
        server.sales.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { id: 1, invoice_number: 'INV-1', total_amount: 680, items: [] }));
      }
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    });
    vi.stubGlobal('fetch', lying);

    await renderPOS();
    await addOneBox();
    await waitFor(() => expect(server.prices.length).toBeGreaterThan(0));

    // the row and the totals show «…», never 680.00, and the till will not ring up a total it cannot derive
    expect(bodyText()).toContain('…');
    expect(bodyText()).not.toContain('٦٨٠٫٠٠');
    expect(submitButton().disabled).toBe(true);
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 50));
    expect(server.sales).toHaveLength(0);
  });
});
