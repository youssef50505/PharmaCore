import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';
import type { MedicineItem } from '@/shared/types';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED: MedicineItem = {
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
};

const CUSTOMER = { id: 4, code: '4', name_en: 'Mona', name_ar: 'منى', phone: '01001234567', address: '1 Nile St' };

function stub(purchases: unknown) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/purchases')) return Promise.resolve(json(200, purchases));
    if (url.includes('/api/customers/recent')) return Promise.resolve(json(200, []));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [CUSTOMER]));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
}

async function pickCustomer() {
  render(<AppProvider><POSPage /></AppProvider>);
  const input = await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
  await userEvent.type(input, 'Mona');
  await userEvent.click(await screen.findByText('Mona'));
  return screen.findByTestId('repeat-last');
}

describe('POSPage repeat last purchase', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('loads the newest completed invoice into the cart at box quantities', async () => {
    stub([{ id: 1, invoice_number: 'INV-9', status: 'completed', items: [{ medicine_id: 10, name_en: 'Ibuprofen 400mg', name_ar: '', quantity: 2, unit: 'box', unit_price: 30, line_total: 60 }] }]);
    const btn = await pickCustomer();
    await userEvent.click(btn);
    expect(await screen.findByText('Last purchase added to the cart')).toBeInTheDocument();
    // the cart line for the medicine exists with 2 boxes
    const row = (await screen.findAllByText('Ibuprofen 400mg'))[0].closest('tr')!;
    expect(row).not.toBeNull();
    expect(screen.getByDisplayValue('2')).toBeInTheDocument();
  });

  it('decomposes a tablet-unit line into boxes, strips and tabs', async () => {
    stub([{ id: 1, invoice_number: 'INV-9', status: 'completed', items: [{ medicine_id: 10, name_en: 'Ibuprofen 400mg', name_ar: '', quantity: 25, unit: 'tablet', unit_price: 1.5, line_total: 37.5 }] }]);
    const btn = await pickCustomer();
    await userEvent.click(btn);
    expect(await screen.findByText('Last purchase added to the cart')).toBeInTheDocument();
    // 25 tablets with 10 per strip and 2 strips per box = 1 box + 0 strips + 5 tabs
    expect(screen.getByDisplayValue('5')).toBeInTheDocument();
  });

  it('names lines it skipped instead of adding them silently', async () => {
    stub([{ id: 1, invoice_number: 'INV-9', status: 'completed', items: [{ medicine_id: 999, name_en: 'Ghost Drug', name_ar: '', quantity: 1, unit: 'box', unit_price: 5, line_total: 5 }] }]);
    const btn = await pickCustomer();
    await userEvent.click(btn);
    expect(await screen.findByText(/skipped: Ghost Drug/)).toBeInTheDocument();
  });

  it('says so when the customer never bought anything', async () => {
    stub([]);
    const btn = await pickCustomer();
    await userEvent.click(btn);
    expect(await screen.findByText('No previous purchases for this customer')).toBeInTheDocument();
  });
});
