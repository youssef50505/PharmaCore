/**
 * A selling price past the shop's limit, on an Arabic screen (#1969 follow-up).
 *
 * Two defects were measured on main: the refusal's own sentence is English and the dialog showed it word for word in
 * the middle of an Arabic screen, and the "approve" button was offered to every role that may edit a medicine, though
 * the server only lets the owner approve - so a pharmacist's click could only collect a 403 in English.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const OWNER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const PHARMACIST = { ...OWNER, id: 2, username: 'shift', full_name_en: 'Pharmacist', full_name_ar: 'صيدلي', role: 'pharmacist' };
const MED = { id: 5, name_en: 'Panadol', name_ar: 'بنادول', brand_name: '', barcode: '1', category: 'General', total_stock: 10, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };

const REFUSAL = 'Changing the selling price from 2.00 to 60.00 is +2900.0%, above the 25% limit. Confirm the new price to save it.';

function mountAs(me: any) {
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    // the shop's limit is a setting the dialog reads, so the sentence can name the same figure the server refused on
    if (url.includes('/api/settings')) return Promise.resolve(json(200, { max_price_change_pct: '25' }));
    if (method === 'PUT') return Promise.resolve(json(422, { detail: REFUSAL, code: 'price_change_needs_approval' }));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    return Promise.resolve(json(200, []));
  }));
}

async function askForApproval() {
  render(<AppProvider><MedicinesPage /></AppProvider>);
  await screen.findByText('بنادول');
  await userEvent.click(screen.getByTitle('تعديل'));
  const decimals = document.querySelectorAll('input[inputmode="decimal"]');
  fireEvent.change(decimals[decimals.length - 1], { target: { value: '60' } });
  const save = screen.getAllByRole('button', { name: 'حفظ' })[0];
  await userEvent.click(save);
}

describe('a price past the limit on an Arabic screen', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.restoreAllMocks();
  });

  it('speaks Arabic in the dialog, never the server sentence', async () => {
    mountAs(OWNER);
    await askForApproval();
    const dialog = await screen.findByRole('dialog');
    expect(dialog.textContent).toContain('تغيير سعر البيع من');
    expect(dialog.textContent).toContain('والحد 25%');
    expect(dialog.textContent).not.toContain('Changing the selling price');
    expect(dialog.textContent).not.toContain('Confirm the new price');
  });

  it('offers the approve button to the owner', async () => {
    mountAs(OWNER);
    await askForApproval();
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'أوافق على السعر الجديد' })).toBeInTheDocument();
  });

  it('tells a pharmacist to ask the owner instead of giving them a button that can only fail', async () => {
    mountAs(PHARMACIST);
    await askForApproval();
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByRole('button', { name: 'أوافق على السعر الجديد' })).toBeNull();
    expect(dialog.textContent).toContain('كلّم المالك');
    // a cashier cannot approve, so nothing may tell them the approval would be recorded under their name
    expect(dialog.textContent).not.toContain('باسمك');
  });
});
