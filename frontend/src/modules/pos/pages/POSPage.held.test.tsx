import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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

/** One cart parked on the server, as `GET /api/held-invoices` returns it. */
const heldRow = (boxes: number) => ({
  id: 1, item_count: boxes, estimated_total: boxes * 30, created_at: '2026-11-30T10:00:00.000Z',
  created_by: { id: 1, en: 'Owner', ar: 'المدير' },
  items: [{ medicine_id: 10, quantity: boxes, unit: 'box' }],
});

/** The server the till talks to: one held cart, resumable once, optionally failing to list. */
function stubServer(opts: { available: number; boxes: number; listStatus?: number; payload?: any; priceChanges?: any[]; repricedTo?: number; resumeStatus?: number; stock?: any[]; notices?: any[] }) {
  const server: { rows: any[]; held: any[]; medicineReads: number; sales: any[] } = {
    rows: opts.listStatus ? [] : [heldRow(opts.boxes)], held: [], medicineReads: 0, sales: [],
  };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) {
      server.medicineReads += 1;
      // the till loads the catalogue at page start; a cart that waited through a price change must show the new one
      return Promise.resolve(json(200, [med(opts.available, server.medicineReads === 1 ? 30 : (opts.repricedTo || 30))]));
    }
    if (url.includes('/api/sales/line-price')) {
      // the till prices every line from the server: answer with the catalogue price it is showing
      return Promise.resolve(linePriceAnswer(url, [med(opts.available, server.medicineReads === 1 ? 30 : (opts.repricedTo || 30))]));
    }
    if (url.includes('/api/sales') && method === 'POST') {
      server.sales.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, { id: 77, invoice_number: 'INV-77', total_amount: 30, items: [] }));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST' && opts.resumeStatus) {
        // the cart is already gone: another till resumed it between this till's list read and this tap
        server.rows = [];
        return Promise.resolve(json(opts.resumeStatus, { detail: 'This held invoice was already decided by another till.', code: 'held_invoice_decided' }));
      }
      if (url.includes('/resume') && method === 'POST') {
        const row = server.rows[0];
        server.rows = server.rows.filter((r) => r.id !== row.id);
        return Promise.resolve(json(200, {
          held_invoice: row,
          sale_payload: {
            customer_id: null, discount_amount: 0, notes: '',
            ...(opts.payload || {}),
            items: row.items.map((i: any) => ({ medicine_id: i.medicine_id, quantity: i.quantity, unit: i.unit, unit_price: 30, discount_amount: 0 })),
          },
          estimate: { total: row.estimated_total },
          price_changes: opts.priceChanges || [],
          stock: opts.stock || {},
          notices: opts.notices || [],
          needs_ack: !!opts.notices,
        }));
      }
      if (method === 'POST') {
        server.held.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { ...heldRow(opts.boxes), id: 9 }));
      }
      if (opts.listStatus) return Promise.resolve(json(opts.listStatus, { detail: 'held list unavailable' }));
      return Promise.resolve(json(200, { count: server.rows.length, held_invoices: server.rows }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

async function openHeldAndResume(opts: { available: number; boxes: number; listStatus?: number; payload?: any; priceChanges?: any[]; repricedTo?: number; stock?: any[]; notices?: any[]; ar?: boolean }) {
  const server = stubServer(opts);
  const user = userEvent.setup();
  render(<AppProvider><POSPage /></AppProvider>);
  // a failed list read leaves the toggle at zero: the panel still has to say why it is empty
  const toggle = opts.ar ? /فواتير معلّقة/ : (opts.listStatus ? /Held \(0\)/ : /Held \(1\)/);
  await user.click(await screen.findByRole('button', { name: toggle }));
  if (!opts.listStatus) await user.click(await screen.findByRole('button', { name: opts.ar ? 'استكمال' : 'Resume' }));
  return server;
}

// TC-POS-HELD-01/02/03: a held invoice comes back whole; a line whose stock fell is never dropped
// silently; and a list that could not be read says so instead of looking empty.
describe('POS held invoices', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('TC-POS-HELD-01 resumes the held line and empties the held list', async () => {
    const server = await openHeldAndResume({ available: 200, boxes: 1 });
    expect(await screen.findByText(/Heldol 400/)).toBeInTheDocument();
    // the cart left the server list, so the till no longer offers it
    expect(server.rows).toHaveLength(0);
    expect(await screen.findByRole('button', { name: /Held \(0\)/ })).toBeInTheDocument();
  });

  it('TC-POS-HELD-02 keeps a line whose stock dropped below the held quantity so the cashier sees it', async () => {
    await openHeldAndResume({ available: 5, boxes: 3 });
    expect(await screen.findByText(/Heldol 400/)).toBeInTheDocument();
  });

  it('TC-POS-HELD-08 a resumed line short of stock says so on the line, with the numbers', async () => {
    await openHeldAndResume({
      available: 5, boxes: 3,
      // the server re-checked the cart when it was resumed: 3 boxes need 60 tablets, the branch has 5
      stock: [{ medicine_id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', available_tablets: 5, needed_tablets: 60, ok: false }],
    });
    const flag = await waitFor(() => {
      const el = document.querySelector('[data-held-short]');
      if (!el) throw new Error('the short line carries no flag');
      return el as HTMLElement;
    });
    expect(flag.textContent).toMatch(/Not enough stock: 5 of 60/);
  });

  it('TC-POS-HELD-09 the short-stock flag reads in Arabic as well', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    await openHeldAndResume({
      available: 5, boxes: 3, ar: true,
      stock: [{ medicine_id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', available_tablets: 5, needed_tablets: 60, ok: false }],
    });
    const flag = await waitFor(() => {
      const el = document.querySelector('[data-held-short]');
      if (!el) throw new Error('the short line carries no flag');
      return el as HTMLElement;
    });
    expect(flag.textContent).toMatch(/المخزون لا يكفي: متاح .* من /);
  });

  it('TC-POS-HELD-10 a resumed line with enough stock carries no short flag', async () => {
    await openHeldAndResume({
      available: 200, boxes: 1,
      stock: [{ medicine_id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', available_tablets: 200, needed_tablets: 20, ok: true }],
    });
    await screen.findByText(/Heldol 400/);
    expect(document.querySelector('[data-held-short]')).toBeNull();
  });

  it('TC-POS-HELD-11 dropping the quantity clears the short flag, so a fixed line is not left looking short', async () => {
    await openHeldAndResume({
      available: 5, boxes: 3,
      stock: [{ medicine_id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', available_tablets: 5, needed_tablets: 60, ok: false }],
    });
    await waitFor(() => expect(document.querySelector('[data-held-short]')).not.toBeNull());
    const box = await screen.findByLabelText(/Heldol 400 - boxes/);
    fireEvent.change(box, { target: { value: '0' } });
    await waitFor(() => expect(document.querySelector('[data-held-short]')).toBeNull());
  });

  it('TC-POS-HELD-12 a resumed cart whose insurance stopped covering says so and refuses to sell until confirmed', async () => {
    const server = await openHeldAndResume({
      available: 200, boxes: 1,
      notices: [{ code: 'held_insurance_inactive', message_en: 'The insurance is not active (MedLife): this invoice is charged at full price. Pick another policy or confirm the full price.', message_ar: 'التأمين مش سارٍ (ميدلايف): الفاتورة هتتحسب بالسعر الكامل.' }],
    });
    const bar = await waitFor(() => {
      const el = document.querySelector('[data-held-notice]');
      if (!el) throw new Error('the resumed cart carries no notice');
      return el as HTMLElement;
    });
    expect(bar.textContent).toMatch(/charged at full price/);
    // the sale must not go through on a cart the pharmacist has not acknowledged, even by the F9 shortcut
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(screen.getByText(/acknowledge the resumed cart/i)).toBeInTheDocument());
    expect(server.sales).toHaveLength(0);
    // confirming the price lets it through
    fireEvent.click(screen.getByRole('button', { name: /Confirm: continue at this price/ }));
    await waitFor(() => expect(document.querySelector('[data-held-notice]')).toBeNull());
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
  });

  it('TC-POS-HELD-13 the notice and its confirm read in Arabic too', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    await openHeldAndResume({
      available: 200, boxes: 1, ar: true,
      notices: [{ code: 'held_insurance_inactive', message_en: 'The insurance is not active (MedLife): this invoice is charged at full price.', message_ar: 'التأمين مش سارٍ (ميدلايف): الفاتورة هتتحسب بالسعر الكامل. اختار بوليصة تانية أو أكّد السعر الكامل.' }],
    });
    const bar = await waitFor(() => {
      const el = document.querySelector('[data-held-notice]');
      if (!el) throw new Error('the resumed cart carries no notice');
      return el as HTMLElement;
    });
    expect(bar.textContent).toMatch(/بالسعر الكامل/);
    expect(bar.textContent).toMatch(/أكّد/);
  });

  it('TC-POS-HELD-14 a coverage change is named on the cart but does not block the sale', async () => {
    const server = await openHeldAndResume({
      available: 200, boxes: 1,
      notices: [{ code: 'held_coverage_changed', blocking: false, old_coverage_pct: 100, new_coverage_pct: 50, customer_share: 15, message_en: 'server sentence', message_ar: 'جملة السيرفر' }],
    });
    const bar = await waitFor(() => {
      const el = document.querySelector('[data-held-notice]');
      if (!el) throw new Error('the resumed cart carries no notice');
      return el as HTMLElement;
    });
    expect(bar.textContent).toMatch(/coverage changed from 100% to 50%/);
    expect(bar.textContent).toMatch(/15\.00/);
    // there is nothing to confirm: the sale is valid, so the bar offers no confirm button and F9 goes through
    expect(screen.queryByRole('button', { name: /Confirm: continue at this price/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Got it/ }));
    await waitFor(() => expect(document.querySelector('[data-held-notice]')).toBeNull());
    fireEvent.keyDown(window, { key: 'F9' });
    await waitFor(() => expect(server.sales).toHaveLength(1));
  });

  it('TC-POS-HELD-16 the coverage notice speaks the digits the rest of the Arabic till uses', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    await openHeldAndResume({
      available: 200, boxes: 1, ar: true,
      notices: [{ code: 'held_coverage_changed', blocking: false, old_coverage_pct: 80, new_coverage_pct: 40, customer_share: 81.6, message_en: 'server sentence', message_ar: 'جملة السيرفر' }],
    });
    const bar = await waitFor(() => {
      const el = document.querySelector('[data-held-notice]');
      if (!el) throw new Error('the resumed cart carries no notice');
      return el as HTMLElement;
    });
    // the cart totals on this screen render Arabic-Indic digits: the notice must not spell the same money in Latin ones
    expect(bar.textContent).toMatch(/[\u0660-\u0669]/);
    expect(bar.textContent).not.toMatch(/81\.60/);
    expect(bar.textContent).not.toMatch(/server sentence/);
  });

  it('TC-POS-HELD-04 a resumed cart keeps the delivery details, the points and the walk-in name it was parked with', async () => {
    const server = await openHeldAndResume({
      available: 200, boxes: 1,
      payload: { order_type: 'delivery', driver_id: 7, customer_name: 'Mona', customer_phone: '0100 000 0000', customer_address: 'Ismailia, Sheik Zayed', redeem_loyalty_points: 50 },
    });
    await screen.findByText(/Heldol 400/);
    // park it again: the draft that goes back to the server is the one that came off it
    fireEvent.keyDown(window, { key: 'F6' });
    await waitFor(() => expect(server.held).toHaveLength(1));
    const body = server.held[0];
    expect(body.order_type).toBe('delivery');
    expect(body.driver_id).toBe(7);
    expect(body.customer_name).toBe('Mona');
    expect(body.customer_phone).toBe('0100 000 0000');
    expect(body.customer_address).toBe('Ismailia, Sheik Zayed');
    expect(body.redeem_loyalty_points).toBe(50);
    expect(body.amount_paid).toBe(0); // a hold settles nothing
  });

  it('TC-POS-HELD-05 a resumed cart shows today\'s price, not the one the till loaded this morning', async () => {
    await openHeldAndResume({
      available: 200, boxes: 1, repricedTo: 32,
      priceChanges: [{ medicine_id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', old_unit_price: 30, new_unit_price: 32 }],
    });
    // the note names the move; the line itself has to agree, or the cashier quotes 30 and F9 refuses the sale
    await waitFor(() => {
      const tr = screen.getByLabelText('Heldol 400 - boxes').closest('tr') as HTMLElement;
      expect(tr.textContent).toContain('32.00');
      expect(tr.textContent).not.toContain('30.00');
    });
  });

  it('TC-POS-HELD-06 a cart another till already took leaves the list instead of staying tappable', async () => {
    // another till resumes it first: this till's Resume gets the 409 and the cart is no longer waiting
    const server = stubServer({ available: 200, boxes: 1, resumeStatus: 409 });
    const user = userEvent.setup();
    render(<AppProvider><POSPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
    await user.click(await screen.findByRole('button', { name: 'Resume' }));
    expect(await screen.findByText(/No held invoices/)).toBeInTheDocument();
    expect(server.rows).toHaveLength(0);
  });

  it('TC-POS-HELD-03 a failed held-list read says so instead of showing an empty list', async () => {
    await openHeldAndResume({ available: 200, boxes: 1, listStatus: 500 });
    expect(await screen.findByTestId('held-error')).toBeInTheDocument();
    expect(screen.queryByText(/No held invoices/)).toBeNull();
  });

  // The slip is the price the customer was told: a cart the sale would refuse must not be parkable in the first place.
  it('TC-POS-HELD-15 the hold button and F6 answer to the same money rules as the sale', async () => {
    const server = await openHeldAndResume({ available: 200, boxes: 1 });
    await screen.findByText(/Heldol 400/);
    // a 30 EGP cart with no discount is parkable
    expect(screen.getByRole('button', { name: /Hold/ })).not.toBeDisabled();
    // a discount bigger than the invoice stops the sale, so it has to stop the hold
    fireEvent.change(document.getElementById('pos-discount') as HTMLInputElement, { target: { value: '40' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /Hold/ })).toBeDisabled());
    // and the F6 shortcut reads the same rule instead of parking it anyway
    fireEvent.keyDown(window, { key: 'F6' });
    await waitFor(() => expect(screen.getByText(/discount is over the allowed limit/i)).toBeInTheDocument());
    expect(server.held).toHaveLength(0);
  });
});
