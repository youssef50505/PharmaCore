import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

const ADMIN = {
  id: 1,
  username: 'admin',
  full_name_en: 'Owner',
  full_name_ar: 'المدير',
  role: 'admin',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  email: 'a@b.c',
  permissions: { pages: ['pos'] },
};

const MED2: MedicineItem = {
  id: 11,
  name_en: 'Augmentin 1g',
  name_ar: 'أوجمنتين ١ جم',
  brand_name: 'Augmentin',
  active_ingredient: 'Amoxicillin',
  barcode: '62210012345678', // the scanner-dropped-digit case below is a substring of this
  category: 'Antibiotics',
  manufacturer: 'GSK',
  dosage_form: 'Tablet',
  strength: '1g',
  package_size: '14 Tablets',
  purchase_price: 40,
  selling_price: 60,
  margin_percent: 33.3,
  min_stock: 5,
  storage_requirements: 'Room temp',
  image_url: '',
  strips_per_box: 2,
  tablets_per_strip: 7,
  available_tablets: 100,
  requires_prescription: false,
  is_active: true,
  available_quantity: 20,
  expired_quantity: 0,
  is_low_stock: false,
  nearest_expiry: '2027-12-01',
  nearest_batch_number: 'B200',
  days_to_expiry: 365,
  is_near_expiry: false,
  batches: [],
};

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

const MED_RX: MedicineItem = {
  ...MED,
  id: 12,
  name_en: 'Tramal 100mg',
  name_ar: 'ترامال ١٠٠ مجم',
  barcode: '999',
  controlled_class: 'narcotic',
} as MedicineItem;

const mockFetch = () =>
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED, MED2, MED_RX]));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED, MED2, MED_RX]));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    })
  );

const renderPOS = async () => {
  render(
    <AppProvider>
      <POSPage />
    </AppProvider>
  );
  await screen.findByRole('button', { name: /فاتورة جديدة/ });
};

describe('POS keyboard shortcuts on an Arabic keyboard layout', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    mockFetch();
  });

  it('Alt+N and Alt+W fire by physical key when the layout types Arabic letters', async () => {
    await renderPOS();
    // Arabic (101) layout: the physical N key produces "ى"
    fireEvent.keyDown(window, { key: 'ى', code: 'KeyN', altKey: true });
    await waitFor(() => expect(screen.getByTitle('Alt+2')).toBeInTheDocument());
    // physical W produces "ص"
    fireEvent.keyDown(window, { key: 'ص', code: 'KeyW', altKey: true });
    await waitFor(() => expect(screen.queryByTitle('Alt+2')).not.toBeInTheDocument());
  });

  it('Alt+D toggles delivery/pickup by physical key', async () => {
    await renderPOS();
    expect(screen.getByText('توصيل (Alt+D)').className).toContain('bg-white');
    fireEvent.keyDown(window, { key: 'ي', code: 'KeyD', altKey: true });
    await waitFor(() => expect(screen.getByText('توصيل (Alt+D)').className).toContain('bg-amber-700'));
  });

  it('the "/" search shortcut opens an empty search when the layout types "ظ"', async () => {
    await renderPOS();
    // Arabic layout: the physical "/" key produces "ظ" (or "؟" with shift)
    fireEvent.keyDown(window, { key: 'ظ', code: 'Slash' });
    const input = await screen.findByPlaceholderText(/امسح الباركود/);
    expect(input).toHaveValue('');
  });

  it('typing an Arabic letter still jumps into search with that letter', async () => {
    await renderPOS();
    fireEvent.keyDown(window, { key: 'ب', code: 'KeyF' });
    const input = await screen.findByPlaceholderText(/امسح الباركود/);
    expect(input).toHaveValue('ب');
  });

  it('US layout keeps working: key "/" without a code opens empty search', async () => {
    await renderPOS();
    fireEvent.keyDown(window, { key: '/' });
    const input = await screen.findByPlaceholderText(/امسح الباركود/);
    expect(input).toHaveValue('');
  });
});

describe('POS barcode-first scanning', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    mockFetch();
  });

  const typeEnter = async (text: string) => {
    await renderPOS();
    fireEvent.keyDown(window, { key: '/' }); // opens the search, like a cashier reaching for the scanner box
    const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
    fireEvent.change(input, { target: { value: text } });
    fireEvent.keyDown(input, { key: 'Enter' });
  };

  it('an exact barcode scan adds the medicine to the cart', async () => {
    await typeEnter('62210012345678');
    // the cart line's qty inputs carry the med name in their aria-label
    await screen.findByLabelText(/أوجمنتين ١ جم - الشرائط/);
  });

  it('a scanner-dropped digit must NOT silently add a fuzzy substring match', async () => {
    await typeEnter('6221001234567'); // one digit short; substring of MED2's barcode
    await screen.findByText(/الباركود ده مش مسجل/);
    expect(screen.queryByLabelText(/أوجمنتين ١ جم -/)).toBeNull(); // no cart line was added
  });

  it('a fuzzy name search still falls back to the highlighted result', async () => {
    await typeEnter('augmentin');
    await screen.findByLabelText(/أوجمنتين ١ جم - الشرائط/);
  });

  it('back-to-back scans add two lines; the second scan never lands in the first row qty cell', async () => {
    await renderPOS();
    fireEvent.keyDown(window, { key: '/' });
    const input = await screen.findByPlaceholderText(/امسح الباركود/);
    fireEvent.change(input, { target: { value: '123' } }); // MED's barcode
    fireEvent.keyDown(input, { key: 'Enter' });
    // the scanner loop keeps the search open, cleared, for the next scan
    const again = await screen.findByPlaceholderText(/امسح الباركود/);
    expect(again).toHaveValue('');
    fireEvent.change(again, { target: { value: '62210012345678' } }); // MED2's barcode
    fireEvent.keyDown(again, { key: 'Enter' });
    // both lines added, and the first row's qty is still 1 strip (not barcode digits)
    const qty = (await screen.findByLabelText(/إيبوبروفين ٤٠٠ مجم - الشرائط/)) as HTMLInputElement;
    expect(qty.value).toBe('1');
    await screen.findByLabelText(/أوجمنتين ١ جم - الشرائط/);
  });

  it('picking from the list (not scanning) still closes the search into the qty cell', async () => {
    await typeEnter('augmentin');
    const qty = (await screen.findByLabelText(/أوجمنتين ١ جم - الشرائط/)) as HTMLInputElement;
    await waitFor(() => expect(qty).toHaveFocus());
  });
});

describe('F9 while the sale is blocked explains instead of dying silently', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    mockFetch();
  });

  it('a controlled med with no prescription: F9 says why and focuses the Rx input', async () => {
    await renderPOS();
    fireEvent.keyDown(window, { key: '/' });
    const input = await screen.findByPlaceholderText(/امسح الباركود/);
    fireEvent.change(input, { target: { value: '999' } }); // Tramal, controlled
    fireEvent.keyDown(input, { key: 'Enter' });
    await screen.findByLabelText(/ترامال ١٠٠ مجم - العلب/);
    fireEvent.keyDown(window, { key: 'F9' });
    await screen.findByText(/كمّل بيانات الروشتة/);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText(/ترامال ١٠٠ مجم: رقم الروشتة/)));
  });

  it('underpaid cash: F9 says why and focuses the paid field', async () => {
    await renderPOS();
    fireEvent.keyDown(window, { key: '/' });
    const input = await screen.findByPlaceholderText(/امسح الباركود/);
    fireEvent.change(input, { target: { value: '123' } }); // Ibuprofen 30 EGP
    fireEvent.keyDown(input, { key: 'Enter' });
    await screen.findByLabelText(/إيبوبروفين ٤٠٠ مجم - العلب/);
    fireEvent.keyDown(window, { key: 'F4' });
    const paid = document.getElementById('pos-amount-paid') as HTMLInputElement;
    fireEvent.change(paid, { target: { value: '1' } });
    fireEvent.keyDown(window, { key: 'F9' });
    await screen.findByText(/المدفوع أقل من المطلوب/);
    expect(document.activeElement).toBe(paid);
  });
});

describe('POS draft restore refreshes stale prices', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    // a held draft from BEFORE the price change: Ibuprofen was 60, the list now says 70
    localStorage.setItem('pharmacore_pos_tabs_v2', JSON.stringify({
      tabs: [{ id: 't1', snap: { cart: [{ lid: 'l1', medicine: { ...MED, selling_price: 60 }, boxes: 1, strips: 0, tabs: 0, discount: 0 }] } }],
      activeTab: 't1',
    }));
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [{ ...MED, selling_price: 70 }]));
        if (url.includes('/api/medicines')) return Promise.resolve(json(200, [{ ...MED, selling_price: 70 }]));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );
  });

  it('a restored draft shows the CURRENT price and says the list moved', async () => {
    await renderPOS();
    // the seeded line survives at its quantity...
    await screen.findByLabelText(/إيبوبروفين ٤٠٠ مجم - العلب/);
    // ...the stale snapshot is swapped for the fresh one, and the cashier hears about the price move
    await screen.findByText(/اتحدّثت أسعار بعض الأصناف/);
  });

  it('a same-price restore stays quiet', async () => {
    localStorage.setItem('pharmacore_pos_tabs_v2', JSON.stringify({
      tabs: [{ id: 't1', snap: { cart: [{ lid: 'l1', medicine: MED, boxes: 1, strips: 0, tabs: 0, discount: 0 }] } }],
      activeTab: 't1',
    }));
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
        if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
        if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
        if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
        if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
        return Promise.resolve(json(200, []));
      })
    );
    await renderPOS();
    await screen.findByLabelText(/إيبوبروفين ٤٠٠ مجم - العلب/);
    await new Promise((r) => setTimeout(r, 300));
    expect(screen.queryByText(/اتحدّثت أسعار بعض الأصناف/)).toBeNull();
  });
});
