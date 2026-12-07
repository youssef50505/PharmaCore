import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';
import type { MedicineItem } from '@/shared/types';

/**
 * The refund price is money the pharmacist reads off this screen, so the test reads it off the screen.
 *
 * The return screen divides the box price by the tablets a box holds (`posMath.tabsPerBox`, posMath.ts:32). The
 * arithmetic is unit tested in posMath.test.ts; what that cannot show is whether this screen puts the answer in the
 * price field and multiplies it out into the total, which is what the customer is handed back. A screen that showed
 * the box price on a tablet line, or rounded the tablet share to a piaster before multiplying, would pass every
 * helper test and still refund the wrong money.
 */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (over: Partial<MedicineItem>): MedicineItem => ({
  id: 10,
  name_en: 'Ibuprofen 400mg',
  name_ar: 'إيبوبروفين ٤٠٠ مجم',
  brand_name: 'Brufen',
  active_ingredient: 'Ibuprofen',
  barcode: '123',
  category: 'Analgesics',
  manufacturer: 'Abbott',
  dosage_form: 'Tablet',
  strength: '400mg',
  package_size: '20 Tablets',
  purchase_price: 20,
  selling_price: 30,
  margin_percent: 33.3,
  min_stock: 5,
  storage_requirements: 'Room temp',
  image_url: '',
  strips_per_box: 2,
  tablets_per_strip: 10,
  available_tablets: 200,
  requires_prescription: false,
  is_active: true,
  available_quantity: 10,
  expired_quantity: 0,
  is_low_stock: false,
  nearest_expiry: '2027-12-01',
  nearest_batch_number: 'B100',
  days_to_expiry: 365,
  is_near_expiry: false,
  batches: [],
  ...over,
});

function stub(medicine: MedicineItem) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [medicine]));
    return Promise.resolve(json(200, []));
  }));
}

/** Add the medicine to the return, then switch the line to the tablet unit and hand back the row. */
async function addAsTablets(medicine: MedicineItem) {
  stub(medicine);
  render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
  const search = await screen.findByPlaceholderText('Search by name or barcode');
  await userEvent.type(search, 'Ibu');
  const hit = await screen.findByRole('button', { name: /Ibuprofen 400mg/ });
  await userEvent.click(hit);
  const row = (await screen.findByText('Ibuprofen 400mg')).closest('tr')!;
  const [unitSelect] = within(row).getAllByRole('combobox');
  await userEvent.selectOptions(unitSelect, 'tablet');
  return row;
}

/** The refund-price field of the line: the only input in the row that takes a decimal. */
const refundPrice = (row: HTMLElement) =>
  (within(row).getAllByRole('textbox').find((el) => el.getAttribute('inputmode') === 'decimal') as HTMLInputElement).value;

/** The quantity field of the line: the only input in the row that takes a whole number. */
const qtyField = (row: HTMLElement) =>
  within(row).getAllByRole('textbox').find((el) => el.getAttribute('inputmode') === 'numeric') as HTMLInputElement;

describe('ReturnInvoice: the refund price the screen shows', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('prices a tablet from the tablets a box holds, not from the box price', async () => {
    // 2 strips of 12 = 24 tablets in the box; 120.00 a box -> 5.00 a tablet
    const row = await addAsTablets(med({ selling_price: 120, strips_per_box: 2, tablets_per_strip: 12 }));
    expect(refundPrice(row)).toBe('5');
    expect(within(row).getByText('EGP 5.00')).toBeInTheDocument(); // the line
    expect(screen.getAllByText('EGP 5.00')).toHaveLength(2); // and the refund total under the table
  });

  it('keeps the tablet share exact, so 24 tablets refund the whole box price', async () => {
    // 25.00 a box of 24 -> 1.0416666... a tablet. Rounded to 1.04 first, 24 tablets would refund 24.96.
    const row = await addAsTablets(med({ selling_price: 25, strips_per_box: 2, tablets_per_strip: 12 }));
    expect(refundPrice(row)).toBe('1.0417');
    const qty = qtyField(row);
    expect(qty.value).toBe('1');
    // the field keeps the last digit when it is emptied (an empty qty is not a qty), so select and replace
    await userEvent.tripleClick(qty);
    await userEvent.keyboard('24');
    expect(qtyField(row).value).toBe('24');
    expect(await within(row).findByText('EGP 25.00')).toBeInTheDocument();
  });

  it('still prices a tablet when the pack fields are empty, and never prints NaN', async () => {
    // a legacy row written before the pack columns were required: 0 and 0 means one "box" of one tablet
    const row = await addAsTablets(med({ selling_price: 30, strips_per_box: 0, tablets_per_strip: 0 }));
    expect(refundPrice(row)).toBe('30');
    expect(screen.queryByText(/NaN|Infinity/)).toBeNull();
    expect(screen.getAllByText('EGP 30.00')).toHaveLength(2); // the line and the refund total
  });
});
