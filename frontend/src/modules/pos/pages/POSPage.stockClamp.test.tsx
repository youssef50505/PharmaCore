import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

/** 37 boxes of 10 strips of 10 tablets: 3,700 tablets on the shelf. */
const MED: MedicineItem = {
  id: 10, name_en: 'Antinal 200mg', name_ar: 'أنتينال', brand_name: '', active_ingredient: '', barcode: '111',
  category: 'x', manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20,
  selling_price: 30, margin_percent: 30, min_stock: 0, storage_requirements: '', image_url: '',
  strips_per_box: 10, tablets_per_strip: 10, available_tablets: 3700, requires_prescription: false, is_active: true,
  available_quantity: 37, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
} as MedicineItem;

/** a cart line for the same medicine, sitting in the other tab */
const heldLine = (boxes: number) => ({ lid: 'held-1', medicine: MED, boxes, strips: 0, tabs: 0, discount: 0 });

function stubServer() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
}

const renderPOS = async () => {
  render(<AppProvider><POSPage /></AppProvider>);
  await screen.findByRole('button', { name: /New invoice|فاتورة جديدة/ });
};

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/Scan barcode|امسح الباركود/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

/** Two tabs: t1 is the one on screen, t2 already holds `heldBoxes` of the same medicine. */
const twoTabsWithAHold = (heldBoxes: number) => {
  localStorage.setItem('pharmacore_pos_tabs_v2', JSON.stringify({
    tabs: [{ id: 't1', snap: null }, { id: 't2', snap: { cart: [heldLine(heldBoxes)] } }],
    activeTab: 't1', checkoutSalt: 's',
  }));
};

describe('a quantity this tab cannot take (#2538)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('takes all 37 boxes the shelf has and lets the strip on the line give way to the box column (#2683)', async () => {
    stubServer();
    await renderPOS();
    await scan('111');
    const boxes = await screen.findByLabelText(/ - boxes$/);
    fireEvent.change(boxes, { target: { value: '99' } });
    // 3,700 tablets on the shelf. The scan left one strip on the line; the column the cashier typed in wins, so the
    // strip gives way and all 37 boxes fit instead of 36 and a strip nobody asked for.
    await waitFor(() => expect((boxes as HTMLInputElement).value).toBe('37'));
    expect(((await screen.findByLabelText(/ - strips$/)) as HTMLInputElement).value).toBe('0');
    // and the toast names the number the field landed on, not a bare "exceeds available stock", and says the strip
    // that was on the line was taken off to make room: the cashier is selling less than the line they were building
    expect(await screen.findByText(/Only 37 box\(es\) available, so the quantity was cut to what the shelf has\./)).toBeInTheDocument();
    expect(screen.getByText(/The 1 strip\(s\) that were on the line were removed to make room for the box\./)).toBeInTheDocument();
  });

  it('speaks the clamp in Arabic, with the number and the strip it took off the line (#2683)', async () => {
    // the cashier in an Egyptian pharmacy reads Arabic, and the e2e that pins this sentence drives the English till
    localStorage.setItem('pharmacore_lang', 'ar');
    stubServer();
    await renderPOS();
    await scan('111');
    const boxes = await screen.findByLabelText(/ - العلب$/);
    fireEvent.change(boxes, { target: { value: '99' } });
    // the same 37 boxes the English test reads, in Arabic-Indic digits (formatNum uses ar-EG)
    await waitFor(() => expect((boxes as HTMLInputElement).value).toBe('37'));
    expect(await screen.findByText(/المتاح ٣٧ علبة بس، والكمية اتقصرت على المتاح في المخزون\./)).toBeInTheDocument();
    // and the sentence that says the strip the scan left on the line was taken off to make room
    expect(screen.getByText(/والشريط اللي كان على السطر \(١\) اتشال عشان العلبة تاخد مكانه\./)).toBeInTheDocument();
  });

  it('lets an empty line take all 37 boxes, so the clamp is not an off-by-one', async () => {
    stubServer();
    await renderPOS();
    await scan('111');
    // the scan puts one strip on the line; take it back off so the line is empty
    const strips = await screen.findByLabelText(/ - strips$/);
    fireEvent.change(strips, { target: { value: '0' } });
    const boxes = await screen.findByLabelText(/ - boxes$/);
    fireEvent.change(boxes, { target: { value: '99' } });
    // 3,700 tablets on the shelf and nothing on the line: all 37 boxes
    await waitFor(() => expect((boxes as HTMLInputElement).value).toBe('37'));
  });

  it('takes what is left after the other tab\'s hold, not zero', async () => {
    twoTabsWithAHold(30); // 3,000 of the 3,700 tablets are held by t2, so 700 are this tab's
    stubServer();
    await renderPOS();
    await scan('111');
    const boxes = await screen.findByLabelText(/ - boxes$/);
    fireEvent.change(boxes, { target: { value: '99' } });
    // 700 tablets are this tab's, and the strip the scan left on the line gives way to the box column: 7 whole boxes
    await waitFor(() => expect((boxes as HTMLInputElement).value).toBe('7'));
    // and the reason names the tab that is holding the rest
    expect(await screen.findByText(/another tab|other tab/i)).toBeInTheDocument();
  });

  it('refuses the line outright when another tab holds every box, and says which tab', async () => {
    twoTabsWithAHold(37); // t2 holds all 3,700 tablets
    stubServer();
    await renderPOS();
    await scan('111');
    // nothing this tab can sell: the till must say so rather than add a line that can only ever be zero
    expect(await screen.findByText(/another tab|other tab/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/ - boxes$/)).toBeNull();
  });
});
