import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

// The cashier's own branch is 2; before /api/auth/me answers activeBranchId falls back to 1 (POSPage.tsx:149), so the
// first catalogue and the first price are branch 1's. Under batch_price each branch's batches carry their own price,
// which is why /api/sales/line-price takes a branch_id at all (sales_service.preview_line_price -> _line_gross).
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 2, branch_name_en: 'Second', branch_name_ar: 'الثاني', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED: MedicineItem = {
  id: 10, name_en: 'Antinal 200mg', name_ar: 'أنتينال', brand_name: '', active_ingredient: '', barcode: '111',
  category: 'x', manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20,
  selling_price: 30, margin_percent: 30, min_stock: 0, storage_requirements: '', image_url: '',
  strips_per_box: 10, tablets_per_strip: 10, available_tablets: 3700, requires_prescription: false, is_active: true,
  available_quantity: 37, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
} as MedicineItem;

/** the batch on branch 1's shelf costs 31.50 a box, the one on branch 2's shelf 45; the catalogue figure is 30, so a
 *  price of 31.50 on the row can only have come from branch 1's quote and not from the medicine object */
const BOX_PRICE: Record<number, number> = { 1: 31.5, 2: 45 };

function stubServer() {
  let open: (v: unknown) => void = () => {};
  const gate = new Promise((res) => { open = res; });
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return gate.then(() => json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) {
      const params = new URL(url, 'http://till.local').searchParams;
      const branch = Number(params.get('branch_id'));
      const quantity = Number(params.get('quantity') || 0);
      const price = BOX_PRICE[branch] ?? 0;
      return Promise.resolve(json(200, { unit_price: price, line_total: Math.round(price * quantity * 100) / 100, branch_id: branch }));
    }
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return { releaseBranchTwo: () => open(null) };
}

describe('a line priced at the branch the cashier is standing at (#2640)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('re-reads the line at the new branch instead of keeping the old branch\'s price', async () => {
    const { releaseBranchTwo } = stubServer();
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByRole('button', { name: /New invoice|فاتورة جديدة/ });

    fireEvent.keyDown(window, { key: '/' });
    const scanInput = await screen.findByPlaceholderText(/Scan barcode|امسح الباركود/);
    fireEvent.change(scanInput, { target: { value: '111' } });
    fireEvent.keyDown(scanInput, { key: 'Enter' });

    // the scan puts one strip on the line; take it off and put a whole box on so the price is one box
    const strips = await screen.findByLabelText(/ - strips$/);
    fireEvent.change(strips, { target: { value: '0' } });
    await waitFor(() => expect((screen.getByLabelText(/ - strips$/) as HTMLInputElement).value).toBe('0'));
    fireEvent.change(screen.getByLabelText(/ - boxes$/), { target: { value: '1' } });

    // branch 1's shelf answers 31.50 a box: a quote, not the 30.00 catalogue figure
    await waitFor(() => expect(document.body.textContent).toContain('31.50'));

    // the cashier's own branch arrives, and its shelf prices the same box at 45
    releaseBranchTwo();
    await waitFor(() => expect(document.body.textContent).toContain('45.00'));
    expect(document.body.textContent).not.toContain('31.50');
  });
});
