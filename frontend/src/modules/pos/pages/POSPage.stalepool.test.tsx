import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

// The cashier's own branch is 2. Before /api/auth/me answers, activeBranchId falls back to 1 (POSPage.tsx:149), so
// the first catalogue read is branch 1's and the second is branch 2's (the reload when activeBranchId changes).
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 2, branch_name_en: 'Second', branch_name_ar: 'الثاني', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (availableTablets: number): MedicineItem => ({
  id: 10, name_en: 'Antinal 200mg', name_ar: 'أنتينال', brand_name: '', active_ingredient: '', barcode: '111',
  category: 'x', manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20,
  selling_price: 30, margin_percent: 30, min_stock: 0, storage_requirements: '', image_url: '',
  strips_per_box: 10, tablets_per_strip: 10, available_tablets: availableTablets, requires_prescription: false, is_active: true,
  available_quantity: Math.floor(availableTablets / 100), expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
} as MedicineItem);

/** branch 1 has one box left, branch 2 has 37 */
const BRANCH_ONE = med(24);
const BRANCH_TWO = med(3700);

/** branch 2's catalogue is held at a gate, so the test decides exactly when the shelf changes under the cart */
function stubServer() {
  let open: (v: unknown) => void = () => {};
  const gate = new Promise((res) => { open = res; });
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) {
      return new Promise((res) => setTimeout(() => res(json(200, ADMIN)), 50));
    }
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [BRANCH_TWO]));
    if (url.includes('/api/medicines')) {
      if (url.includes('branch_id=2')) return gate.then(() => json(200, [BRANCH_TWO]));
      return Promise.resolve(json(200, [BRANCH_ONE]));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return { releaseBranchTwo: () => open(null) };
}

describe('a quantity typed while the till still held the wrong branch\'s shelf (#2577)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('keeps the typed quantity once the right branch\'s shelf arrives', async () => {
    const { releaseBranchTwo } = stubServer();
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByRole('button', { name: /New invoice|فاتورة جديدة/ });

    // the scan happens while the fallback list (one box on the shelf) is the only one loaded
    fireEvent.keyDown(window, { key: '/' });
    const scanInput = await screen.findByPlaceholderText(/Scan barcode|امسح الباركود/);
    fireEvent.change(scanInput, { target: { value: '111' } });
    fireEvent.keyDown(scanInput, { key: 'Enter' });

    const strips = await screen.findByLabelText(/ - strips$/);
    fireEvent.change(strips, { target: { value: '2' } });
    // the row re-renders after the strips change, so wait for it to settle and ask for the box input again
    await waitFor(() => expect((screen.getByLabelText(/ - strips$/) as HTMLInputElement).value).toBe('2'));
    fireEvent.change(screen.getByLabelText(/ - boxes$/), { target: { value: '2' } });
    // one box on the shelf cannot take two boxes on the line: the clamp lands on zero
    await waitFor(() => expect((screen.getByLabelText(/ - boxes$/) as HTMLInputElement).value).toBe('0'));

    // the cashier's own branch's catalogue arrives: 37 boxes on the shelf, and two of them fit on this line
    releaseBranchTwo();
    await waitFor(() => expect((screen.getByLabelText(/ - boxes$/) as HTMLInputElement).value).toBe('2'));
  });
});
