import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

/** A medicine whose whole stock is open tablets has 0 whole boxes and is not empty (#1254).
 *
 * The serializer floors the box count and sends the tablet total and the low-stock verdict beside it, so the screen
 * must not paint a red 0 for a medicine that holds 25 loose tablets of a 30-tablet box.
 */
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const LOOSE_ONLY = {
  id: 7, name_en: 'Augmentin', name_ar: 'أوجمنتين', brand_name: '', barcode: '2', category: 'General',
  total_stock: 0, min_stock: 2, purchase_price: 1, selling_price: 2, margin_percent: 50, is_active: true,
  available_quantity: 0, available_tablets: 25, expired_quantity: 0, is_low_stock: true,
  batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '',
};

function setup(lang: string) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [LOOSE_ONLY]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><MedicinesPage /></AppProvider>);
}

describe('a medicine with only loose tablets is not shown as empty', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('prints the tablets instead of a red zero (Arabic)', async () => {
    setup('ar');
    expect(await screen.findByText('أوجمنتين')).toBeInTheDocument();
    const pill = screen.getByTestId('availability-7');
    expect(screen.getByText(/٢٥ قرص/)).toBeInTheDocument();
    expect(pill.textContent).toContain('٢٥ قرص');
    expect(pill.textContent).not.toBe('٠');
    expect(pill.className).not.toContain('rose');
  });

  it('prints the tablets instead of a red zero (English)', async () => {
    setup('en');
    expect(await screen.findByText('Augmentin')).toBeInTheDocument();
    const pill = screen.getByTestId('availability-7');
    expect(screen.getByText(/25 tablets/)).toBeInTheDocument();
    expect(pill.textContent).toContain('25 tablets');
    expect(pill.className).not.toContain('rose');
  });
});
