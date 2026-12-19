import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

// #2163, on the glass: the cashier reads the tax row and the net out loud, so the number the screen shows has to be
// the number the ledger records. The unit test proves the maths; this one proves the screen is showing it.

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (id: number, name: string, barcode: string, treatment: string): MedicineItem => ({
  id, name_en: name, name_ar: name, brand_name: '', active_ingredient: '', barcode, category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 50, selling_price: 100, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 1, tablets_per_strip: 1, available_tablets: 200, requires_prescription: false,
  is_active: true, available_quantity: 200, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
  tax_treatment: treatment, tax_reason_code: treatment === 'shop' ? 'shop_default' : 'vat_exempt_medicine',
} as MedicineItem);

const TAXED = med(10, 'Taxed', '111', 'shop');
const EXEMPT = med(11, 'Exempt', '222', 'exempt');

const stubServer = () => {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [TAXED, EXEMPT]));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [TAXED, EXEMPT]));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, { tax_rate: '14' }));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    return Promise.resolve(json(200, []));
  }));
};

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

/** The screen prints Arabic-Indic digits with bidi marks; the assertion reads the number, not the glyphs. */
const plain = (t: string | null | undefined) =>
  (t || '')
    .replace(/[\u0660-\u0669]/g, (d) => String(d.charCodeAt(0) - 0x0660))
    .replace(/[\u200e\u200f\u2066-\u2069]/g, '')
    .replace(/\u066b/g, '.')
    .replace(/\u066a/g, '%');

describe('the till shows the tax the server will charge (#2163)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    stubServer();
  });

  it('taxes the taxed line only, and the net on the glass is the server figure', async () => {
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByRole('button', { name: /فاتورة جديدة/ });
    await scan('111');
    await scan('222');

    // the server bills 214.00 for this basket: 200.00 net plus 14.00 on the taxed line alone
    await waitFor(() => expect(plain(screen.getByTestId('pos-tax-row').textContent)).toContain('14.00'), { timeout: 4000 });
    // the whole basket at 14% would read 28.00: that is the defect, on the screen
    expect(plain(screen.getByTestId('pos-tax-row').textContent)).not.toContain('28.00');
    await waitFor(() => expect(plain(document.body.textContent)).toContain('214.00'), { timeout: 4000 });
  });
});
