import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';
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

const mockFetch = () =>
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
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
