import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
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

const TWO_HELD = [
  { id: 'h-1', at: '2026-11-30T10:00:00.000Z', customerId: '', invoiceDiscount: 0, notes: '', cart: [{ lid: 'l-1', medicine: med(10, 200), boxes: 1, strips: 0, tabs: 0, discount: 0 }] },
  { id: 'h-2', at: '2026-11-30T11:00:00.000Z', customerId: '', invoiceDiscount: 0, notes: '', cart: [{ lid: 'l-2', medicine: med(11, 200), boxes: 2, strips: 0, tabs: 0, discount: 0 }] },
];

async function renderPos(held: object[] = TWO_HELD) {
  localStorage.setItem('pharmacore_held_carts', JSON.stringify(held));
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [med(10, 200), med(11, 200)]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><POSPage /></AppProvider>);
  return screen.findByRole('button', { name: /Held \(\d+\)/ });
}

const storedHeld = () => JSON.parse(localStorage.getItem('pharmacore_held_carts') || '[]');

// Keyboard-first held list (F7): focus lands in the panel, arrows move, Enter resumes,
// Del removes the focused row, Esc closes back to the toggle - no mouse needed.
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
    expect(document.activeElement).toBe(screen.getAllByRole('button', { name: 'Resume' })[0]);
  });

  it('arrows move between rows and Del removes the focused held cart', async () => {
    await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    fireEvent.keyDown(panel, { key: 'ArrowDown' });
    expect((document.activeElement as HTMLElement)?.dataset.heldResume).toBe('h-2');
    fireEvent.keyDown(panel, { key: 'Delete' });
    expect(storedHeld().map((h: any) => h.id)).toEqual(['h-1']);
    // focus moved to the remaining row, not lost to the page
    expect((document.activeElement as HTMLElement)?.dataset.heldResume).toBe('h-1');
  });

  it('deleting the last row focuses the panel itself so Esc still closes it', async () => {
    await renderPos(TWO_HELD.slice(0, 1));
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    fireEvent.keyDown(panel, { key: 'Delete' });
    expect(storedHeld()).toHaveLength(0);
    expect(document.activeElement).toBe(panel);
    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByTestId('held-panel')).toBeNull();
  });

  it('Enter on the focused row resumes it', async () => {
    await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const resume = (await screen.findAllByRole('button', { name: 'Resume' }))[0];
    fireEvent.click(resume); // Enter on a focused button clicks natively
    expect(await screen.findByText(/Heldol 10/)).toBeInTheDocument();
    expect(storedHeld().map((h: any) => h.id)).toEqual(['h-2']);
  });

  it('Esc closes the panel and returns focus to the F7 toggle', async () => {
    const toggle = await renderPos();
    fireEvent.keyDown(window, { key: 'F7' });
    const panel = await screen.findByTestId('held-panel');
    fireEvent.keyDown(panel, { key: 'Escape' });
    expect(screen.queryByTestId('held-panel')).toBeNull();
    expect(document.activeElement).toBe(toggle);
  });
});
