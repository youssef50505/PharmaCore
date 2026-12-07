import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const owner = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const listed = { brand_name: '', barcode: '6221001999991', category: 'General', min_stock: 2, purchase_price: 1, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '', id: 5, name_en: 'Panadol', name_ar: 'بنادول', selling_price: 36.5, official_price: 36.5, egs_tax_code: 'EG-674859545-123456784' };

function setup() {
  const posts: { url: string; body: any }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, owner));
      if (url.includes('/api/medicines') && init?.method === 'POST') {
        posts.push({ url, body: JSON.parse(init.body) });
        return Promise.resolve(json(200, { ...listed, id: 9 }));
      }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [listed]));
      if (url.includes('/import/runs')) return Promise.resolve(json(200, []));
      return Promise.resolve(json(200, []));
    }),
  );
  return posts;
}

describe('the new-medicine form (#1737, #1846)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('opens with an empty barcode instead of a made-up number', async () => {
    setup();
    const u = userEvent.setup();
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await u.click(await screen.findByRole('button', { name: /Add Medicine/i }));
    const barcode = (await screen.findByPlaceholderText(/Leave empty if the pack has none/i)) as HTMLInputElement;
    // a number that is on no box is one the scanner never finds, and the duplicate guard then refuses the save
    expect(barcode.value).toBe('');
  });

  it('carries the EGS code the pharmacist types into the request', async () => {
    const posts = setup();
    const u = userEvent.setup();
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await u.click(await screen.findByRole('button', { name: /Add Medicine/i }));
    const form = within(document.querySelector('form') as HTMLElement);
    await u.type(form.getByPlaceholderText('EG-674859545-123456784'), 'EG-674859545-123456784');
    const textboxes = form.getAllByRole('textbox');
    await u.type(textboxes[0], 'Panadol X');
    await u.type(textboxes[1], 'بنادول اكس');
    // opening stock needs the lot number printed on the pack (#1462), so this form is saved with no opening stock
    const openingQty = textboxes.find((el) => (el as HTMLInputElement).value === '25')!;
    await u.clear(openingQty);
    await u.type(openingQty, '0');
    await u.click(form.getByRole('button', { name: /^Save$/i }));
    await waitFor(() => expect(posts.length).toBe(1));
    expect(posts[0].body.egs_tax_code).toBe('EG-674859545-123456784');
  });
});
