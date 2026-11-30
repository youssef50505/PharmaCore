import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

// Test plan (held invoices):
//  H01 resuming a held invoice keeps every line, even one whose stock dropped while it was held
//      (the sale is then refused by the server with the stock message, the cashier never loses a line silently)
//  H02 a held invoice that is not resumed stays in the held list; resuming removes it from the list

const ADMIN = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos', 'shifts'] },
};

const med = (id: number, name: string, avail: number): MedicineItem => ({
  id, name_en: name, name_ar: name, brand_name: '', active_ingredient: '', barcode: `B${id}`, category: 'x', manufacturer: 'x',
  dosage_form: 'Tablet', strength: '1', package_size: '1', purchase_price: 5, selling_price: 10, margin_percent: 50, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 1, tablets_per_strip: 1, available_tablets: avail,
  requires_prescription: false, is_active: true, available_quantity: avail, expired_quantity: 0, is_low_stock: false,
  nearest_expiry: '2027-12-01', nearest_batch_number: 'B1', days_to_expiry: 365, is_near_expiry: false, batches: [],
} as MedicineItem);

const line = (m: MedicineItem, boxes: number) => ({ lid: `l-${m.id}`, medicine: m, boxes, strips: 0, tabs: 0, discount: 0 });

describe('POS held invoices', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  const mount = (stockNow: MedicineItem[]) => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, stockNow));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    }));
    return render(<AppProvider><POSPage /></AppProvider>);
  };

  it('H01/H02 resume keeps a line whose stock dropped, and removes the held entry', async () => {
    const ok = med(1, 'Panadol Held', 50);
    const low = med(2, 'Augmentin Held', 1); // 1 box on the shelf now, 5 were held
    localStorage.setItem('pharmacore_held_carts', JSON.stringify([
      { id: 'h-1', at: '2026-11-30T10:00:00Z', cart: [line(ok, 2), line(low, 5)], customerId: '', invoiceDiscount: 0, notes: '' },
    ]));
    const user = userEvent.setup();
    mount([ok, low]);
    await user.click(await screen.findByRole('button', { name: /held|معلق/i }));
    await user.click(await screen.findByRole('button', { name: /resume|استكمال/i }));
    expect(await screen.findAllByText(/Panadol Held/)).not.toHaveLength(0);
    expect(await screen.findAllByText(/Augmentin Held/)).not.toHaveLength(0);
    expect(JSON.parse(localStorage.getItem('pharmacore_held_carts') || '[]')).toHaveLength(0);
  });
});
