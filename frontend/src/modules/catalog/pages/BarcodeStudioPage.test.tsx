import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { BarcodeStudioPage } from '@/modules/catalog/pages/BarcodeStudioPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const MED = { id: 3, name_en: 'Panadol', name_ar: 'بنادول', barcode: '6221234567890', selling_price: 25, available_quantity: 12, nearest_expiry: '2027-03-15', nearest_batch_number: 'B1' };

function setup(medsStatus = 200) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(medsStatus, medsStatus === 200 ? [MED] : { detail: 'Medicines are unavailable' }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><BarcodeStudioPage /></AppProvider>);
}

describe('BarcodeStudioPage', () => {
  beforeEach(() => vi.unstubAllGlobals());

  it('shows the quantity and expiry in Arabic digits', async () => {
    setup();
    expect(await screen.findByText('١٢')).toBeInTheDocument();
    expect(screen.getByText(/٢٠٢٧/)).toBeInTheDocument();
  });

  it('keeps the label sheet valid when the copies field is cleared', async () => {
    setup();
    const user = userEvent.setup();
    const copies = await screen.findByLabelText('عدد الملصقات');
    await user.clear(copies);
    expect(document.querySelectorAll('.print-area > div')).toHaveLength(1);
  });

  it('tells the user when the medicine list fails to load', async () => {
    setup(500);
    expect(await screen.findByText(/Medicines are unavailable/)).toBeInTheDocument();
  });

  it('tells the user when the selected barcode cannot be drawn instead of showing an empty panel', async () => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [{ ...MED, barcode: '٦٢٢١٢٣٤٥٦٧٨٩٠' }]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><BarcodeStudioPage /></AppProvider>);
    expect(await screen.findByRole('alert')).toHaveTextContent(/CODE-128 cannot encode/);
  });
});
