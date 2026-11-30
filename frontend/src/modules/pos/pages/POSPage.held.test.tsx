import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (available_tablets: number) => ({
  id: 10, name_en: 'Heldol 400', name_ar: 'هيلدول', brand_name: '', active_ingredient: '', barcode: '123', category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets, requires_prescription: false,
  is_active: true, available_quantity: Math.floor(available_tablets / 20), expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
});

const heldCart = (boxes: number) => [{ id: 'h-1', at: '2026-11-30T10:00:00.000Z', customerId: '', invoiceDiscount: 0, notes: '',
  cart: [{ lid: 'l-1', medicine: med(200), boxes, strips: 0, tabs: 0, discount: 0 }] }];

async function openHeldAndResume(available: number, boxes: number) {
  localStorage.setItem('pharmacore_held_carts', JSON.stringify(heldCart(boxes)));
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [med(available)]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  const user = userEvent.setup();
  render(<AppProvider><POSPage /></AppProvider>);
  await user.click(await screen.findByRole('button', { name: /Held \(1\)/ }));
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
}

// TC-POS-HELD-01/02: a held invoice comes back whole; a line whose stock fell is never dropped silently
describe('POS held invoices', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('TC-POS-HELD-01 resumes the held line and empties the held list', async () => {
    await openHeldAndResume(200, 1);
    expect(await screen.findByText(/Heldol 400/)).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem('pharmacore_held_carts') || '[]')).toHaveLength(0);
  });

  it('TC-POS-HELD-02 keeps a line whose stock dropped below the held quantity so the cashier sees it', async () => {
    await openHeldAndResume(5, 3);
    expect(await screen.findByText(/Heldol 400/)).toBeInTheDocument();
  });
});
