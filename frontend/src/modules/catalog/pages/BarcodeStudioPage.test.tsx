import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { BarcodeStudioPage } from '@/modules/catalog/pages/BarcodeStudioPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const MED = { id: 3, name_en: 'Panadol', name_ar: 'بنادول', barcode: '6221234567890', selling_price: 25, available_quantity: 12, nearest_expiry: '2027-03-15', nearest_batch_number: 'B1' };

function setup(medsStatus = 200, med: Record<string, unknown> = MED, list: unknown[] = [MED]) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines/barcode/')) return Promise.resolve(url.endsWith('/6221234567890') ? json(200, med) : json(404, { detail: 'No medicine found matching this barcode.' }));
    if (url.includes('/api/medicines')) return Promise.resolve(json(medsStatus, medsStatus === 200 ? list : { detail: 'Medicines are unavailable' }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><BarcodeStudioPage /></AppProvider>);
}

describe('BarcodeStudioPage', () => {
  beforeEach(() => vi.unstubAllGlobals());

  it('shows the quantity and expiry in Arabic digits', async () => {
    setup();
    expect(await screen.findByText('١٢')).toBeInTheDocument();
    expect(screen.getAllByText(/٢٠٢٧/).length).toBeGreaterThan(0);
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

  it('writes the label expiry in Arabic digits in the Arabic UI', async () => {
    setup();
    await screen.findByLabelText('عدد الملصقات');
    const labels = Array.from(document.querySelectorAll('.print-area > div'));
    expect(labels.length).toBeGreaterThan(0);
    for (const label of labels) {
      expect(label.textContent).not.toMatch(/2027|27-03/);
      expect(label.textContent).toMatch(/٢٠٢٧|٢٧/);
    }
  });

  it('finds the medicine when a 2D GS1 pack code is scanned', async () => {
    setup(200, { ...MED, id: 4, name_en: 'Scanned', name_ar: 'ممسوح' });
    const user = userEvent.setup();
    await screen.findByLabelText('عدد الملصقات');
    await user.type(screen.getByPlaceholderText(/امسح/), '(01)06221234567890(17)270331(10)B1{Enter}');
    expect(await screen.findByRole('heading', { name: 'ممسوح' })).toBeInTheDocument();
  });

  it('shows an empty state when the catalogue has no medicines', async () => {
    setup(200, MED, []);
    expect(await screen.findByText(/لا توجد أدوية/)).toBeInTheDocument();
  });
});
