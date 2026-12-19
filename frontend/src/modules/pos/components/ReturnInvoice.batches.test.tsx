import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';
import type { MedicineItem } from '@/shared/types';

/**
 * The till asks the server for the selling view of the catalogue (`view=pos`), which leaves the per-batch list
 * out - 29% of a 5.8 MB payload. The returns screen must NOT inherit that: a returned box has to be tied to the
 * batch it came from, so this screen asks for the full row and offers the batches it gets back.
 *
 * If the deferral ever reaches this screen, it opens without its batches and the pharmacist cannot say which box
 * came back. That is the failure this file guards, and it is asserted on the options the screen actually shows,
 * not on the URL alone.
 */
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Ibuprofen 400mg', name_ar: 'إيبوبروفين ٤٠٠ مجم', brand_name: 'Brufen',
  active_ingredient: 'Ibuprofen', barcode: '123', category: 'Analgesics', manufacturer: 'Abbott',
  dosage_form: 'Tablet', strength: '400mg', package_size: '20 Tablets', purchase_price: 20, selling_price: 30,
  margin_percent: 33.3, min_stock: 5, storage_requirements: 'Room temp', image_url: '', strips_per_box: 2,
  tablets_per_strip: 10, available_tablets: 200, requires_prescription: false, is_active: true,
  available_quantity: 10, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2029-01-01',
  nearest_batch_number: 'B-OLD', days_to_expiry: 400, is_near_expiry: false,
  batches: [
    { id: 501, batch_number: 'B-OLD', branch_id: 1, status: 'active', days_left: 400, quantity: 6, expiry_date: '2029-01-01' },
    { id: 502, batch_number: 'B-NEW', branch_id: 1, status: 'active', days_left: 700, quantity: 4, expiry_date: '2030-01-01' },
  ],
} as unknown as MedicineItem;

const medicineCalls: string[] = [];

function stub() {
  medicineCalls.length = 0;
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) {
      medicineCalls.push(url);
      return Promise.resolve(json(200, [MED]));
    }
    return Promise.resolve(json(200, []));
  }));
}

describe('the returns screen keeps its batches', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.unstubAllGlobals();
  });

  it('asks for the full row and offers the batches it received', async () => {
    stub();
    render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
    const search = await screen.findByPlaceholderText('Search by name or barcode');
    await userEvent.type(search, 'Ibu');
    await userEvent.click(await screen.findByRole('button', { name: /Ibuprofen 400mg/ }));

    const row = (await screen.findByText('Ibuprofen 400mg')).closest('tr')!;
    // the batches are the point of this screen: the option the pharmacist picks must be there
    await waitFor(() => {
      const options = Array.from(row.querySelectorAll('option')).map((o) => o.textContent || '');
      expect(options.join(' | ')).toContain('B-OLD');
    });
    // and they arrived because this screen did not ask for the selling view
    expect(medicineCalls.length).toBeGreaterThan(0);
    expect(medicineCalls.some((u) => u.includes('view=pos'))).toBe(false);
    expect(within(row).getByText(/Ibuprofen 400mg/)).toBeInTheDocument();
  });
});
