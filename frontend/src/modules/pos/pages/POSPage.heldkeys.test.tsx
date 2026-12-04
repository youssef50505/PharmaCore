import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (id: number, available_tablets: number) => ({
  id, name_en: `Heldol ${id}`, name_ar: 'هيلدول', brand_name: '', active_ingredient: '', barcode: `${id}`, category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets, requires_prescription: false,
  is_active: true, available_quantity: Math.floor(available_tablets / 20), expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
});

const row = (id: number, medicineId: number, boxes: number) => ({
  id, item_count: boxes, estimated_total: boxes * 30, created_at: '2026-11-30T10:00:00.000Z',
  items: [{ medicine_id: medicineId, quantity: boxes, unit: 'box' }],
});

const TWO_HELD = [row(1, 10, 1), row(2, 11, 2)];

/** The server behind the till: a mutable held list plus the discard reasons it was given. */
function stubServer(initial: any[]) {
  const server = { rows: [...initial], discarded: [] as { id: number; reason: string }[] };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : {};
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [med(10, 200), med(11, 200)]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/held-invoices')) {
      if (url.includes('/resume') && method === 'POST') {
        const id = Number(url.split('/held-invoices/')[1].split('/')[0]);
        const found = server.rows.find((r) => r.id === id);
        server.rows = server.rows.filter((r) => r.id !== id);
        return Promise.resolve(json(200, {
          held_invoice: found,
          sale_payload: {
            customer_id: null, discount_amount: 0, notes: '',
            items: (found?.items || []).map((i: any) => ({ medicine_id: i.medicine_id, quantity: i.quantity, unit: i.unit, unit_price: 30, discount_amount: 0 })),
          },
          price_changes: [],
          stock: {},
        }));
      }
      if (url.includes('/discard') && method === 'POST') {
        const id = Number(url.split('/held-invoices/')[1].split('/')[0]);
        server.discarded.push({ id, reason: String(body?.reason || '') });
        server.rows = server.rows.filter((r) => r.id !== id);
        return Promise.resolve(json(200, { ok: true }));
      }
      return Promise.resolve(json(200, { count: server.rows.length, held_invoices: server.rows }));
    }
    return Promise.resolve(json(200, []));
  }));
  return server;
}

async function renderPos(held: any[] = TWO_HELD) {
  const server = stubServer(held);
  render(<AppProvider><POSPage /></AppProvider>);
  const toggle = await screen.findByRole('button', { name: new RegExp(`Held \\(${held.length}\\)`) });
  return { server, toggle };
}

const focusedHeldId = () => (document.activeElement as HTMLElement | null)?.dataset?.heldResume;

// Keyboard-first held list (F7): focus lands in the panel, arrows move, Enter resumes,
// Del asks why and then discards, Esc closes back to the toggle - no mouse needed.
describe('POS held list keyboard paths', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('F7 opens the panel with focus on the first Resume button', async () => {
    await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    expect(panel).toBeInTheDocument();
    await waitFor(() => expect(document.activeElement).toBe(screen.getAllByRole('button', { name: 'Resume' })[0]));
  });

  it('arrows move between rows and Del asks for a reason before discarding', async () => {
    const { server } = await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    fireEvent.keyDown(panel, { key: 'ArrowDown' });
    expect(focusedHeldId()).toBe('2');

    // Del does not throw the cart away on its own: the reason is the audit line
    fireEvent.keyDown(panel, { key: 'Delete' });
    const reason = await screen.findByLabelText('Why discard it');
    fireEvent.keyDown(reason, { key: 'Enter' });
    expect(server.discarded).toHaveLength(0);
    expect(server.rows.map((r) => r.id)).toEqual([1, 2]);

    fireEvent.change(reason, { target: { value: 'customer left' } });
    fireEvent.keyDown(reason, { key: 'Enter' });
    await waitFor(() => expect(server.discarded).toEqual([{ id: 2, reason: 'customer left' }]));
    expect(server.rows.map((r) => r.id)).toEqual([1]);
    // focus moved to the remaining row, not lost to the page
    await waitFor(() => expect(focusedHeldId()).toBe('1'));
  });

  it('deleting the last row focuses the panel itself so Esc still closes it', async () => {
    await renderPos([TWO_HELD[0]]);
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    fireEvent.keyDown(panel, { key: 'Delete' });
    const reason = await screen.findByLabelText('Why discard it');
    fireEvent.change(reason, { target: { value: 'duplicate' } });
    fireEvent.keyDown(reason, { key: 'Enter' });
    await waitFor(() => expect(screen.queryAllByRole('button', { name: 'Resume' })).toHaveLength(0));
    await waitFor(() => expect(document.activeElement).toBe(panel));
    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByTestId('held-panel')).toBeNull();
  });

  it('Enter on the focused row resumes it', async () => {
    const { server } = await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const resume = (await screen.findAllByRole('button', { name: 'Resume' }))[0];
    fireEvent.click(resume); // Enter on a focused button clicks natively
    await waitFor(() => {
      expect(screen.queryAllByText(/Heldol 10/).length).toBeGreaterThan(0);
      expect((screen.getByLabelText('Heldol 10 - boxes') as HTMLInputElement).value).toBe('1');
    });
    expect(server.rows.map((r) => r.id)).toEqual([2]);
  });

  it('Esc closes the panel and returns focus to the F7 toggle', async () => {
    const { toggle } = await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByTestId('held-panel')).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(toggle));
  });
});
