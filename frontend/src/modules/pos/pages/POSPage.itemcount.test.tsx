import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Antinal 200mg', name_ar: 'أنتينال', brand_name: '', active_ingredient: '', barcode: '555', category: 'x', manufacturer: 'm',
  dosage_form: 'Capsule', strength: '', package_size: '', purchase_price: 20, selling_price: 36.5, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 12, available_tablets: 200, requires_prescription: false,
  is_active: true, available_quantity: 10, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B2622-M1', days_to_expiry: 400, is_near_expiry: false, batches: [],
};

// The header says how many items the bill has, and a pharmacist reads "أصناف الفاتورة" as the number of things on the
// bill. It counted units instead: one medicine rung as 1 strip plus 3 loose tablets read (4) over a single line, and
// "2 boxes of Panadol" read (2) for one item (#2652).
function stub() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
    if (url.includes('/api/customers/recent')) return Promise.resolve(json(200, []));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, []));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
}

async function addAntinal() {
  render(<AppProvider><POSPage /></AppProvider>);
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: '555' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByLabelText(/Antinal 200mg - boxes/i);
}

function setQty(part: 'boxes' | 'strips' | 'tabs', value: number) {
  const input = screen.getByLabelText(new RegExp(`Antinal 200mg - ${part}`, 'i'));
  fireEvent.change(input, { target: { value: String(value) } });
}

const header = (n: number) => new RegExp(`Invoice items \\(${n}\\)|أصناف الفاتورة \\(${n}\\)`);

describe('the invoice header counts lines, not units', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    stub();
  });

  it('counts one line of 1 strip plus 3 tablets as one item', async () => {
    await addAntinal();
    setQty('boxes', 0);
    setQty('strips', 1);
    setQty('tabs', 3);
    await waitFor(() => expect(screen.getByLabelText(/Antinal 200mg - tabs/i)).toHaveValue('3'));
    expect(screen.getByText(header(1))).toBeInTheDocument();
  });

  it('counts a one-line cart of two boxes as one item', async () => {
    await addAntinal();
    setQty('boxes', 2);
    await waitFor(() => expect(screen.getByLabelText(/Antinal 200mg - boxes/i)).toHaveValue('2'));
    expect(screen.getByText(header(1))).toBeInTheDocument();
  });

  it('still reads zero on an empty cart', async () => {
    render(<AppProvider><POSPage /></AppProvider>);
    expect(await screen.findByText(header(0))).toBeInTheDocument();
  });
});
