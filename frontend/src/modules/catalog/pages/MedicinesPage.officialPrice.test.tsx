import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

const owner = (role: string) => ({ id: 1, username: role, full_name_en: 'Owner', full_name_ar: 'المدير', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const base = { brand_name: '', barcode: '1', category: 'General', min_stock: 2, purchase_price: 1, margin_percent: 50, is_active: true, available_quantity: 5, expired_quantity: 0, is_low_stock: false, batches: [], active_ingredient: '', storage_requirements: '', manufacturer: '' };
const WITH = { ...base, id: 5, name_en: 'Panadol', name_ar: 'بنادول', selling_price: 36.5, official_price: 36.5 };
const WITHOUT = { ...base, id: 6, name_en: 'Brufen', name_ar: 'بروفين', selling_price: 20, official_price: null };

function setup(role: string) {
  const urls: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      urls.push(url);
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, owner(role)));
      if (url.includes('/price-history')) return Promise.resolve(json(200, [{ id: 1, field: 'official_price', old: 10, new: 12, rule: 'file', batch_id: null, run_id: 4, effective_date: '2026-11-20', user_id: 1, at: '2026-11-20T10:00:00' }]));
      if (url.includes('/api/medicines/') && url.includes('/history')) return Promise.resolve(json(200, []));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [WITH, WITHOUT]));
      if (url.includes('/import/runs')) return Promise.resolve(json(200, []));
      return Promise.resolve(json(200, []));
    }),
  );
  return urls;
}

describe('MedicinesPage official price and import entry', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('shows the official price in the list and a dash when none was loaded', async () => {
    setup('admin');
    render(<AppProvider><MedicinesPage /></AppProvider>);
    const rows = (await screen.findByText('Panadol')).closest('tr')!;
    expect(rows).toHaveTextContent(/Official:\s*EGP\s*36\.50|Official:.*36\.50/);
    const noPrice = screen.getByText('Brufen').closest('tr')!;
    expect(noPrice).toHaveTextContent('Official: N/A');
  });

  it('detail shows the official price and loads price history for the owner', async () => {
    const urls = setup('admin');
    const u = userEvent.setup();
    render(<AppProvider><MedicinesPage /></AppProvider>);
    const row = (await screen.findByText('Panadol')).closest('tr')!;
    await u.click(within(row).getByTitle('History & Batches'));
    const history = await screen.findByTestId('price-history');
    expect(history).toHaveTextContent('Official price');
    expect(history).toHaveTextContent('Import #4');
    expect(urls.some((x) => x.includes('/api/catalog/medicines/5/price-history'))).toBe(true);
  });

  it('an assistant sees the official price but cannot import or read price history', async () => {
    const urls = setup('assistant');
    const u = userEvent.setup();
    render(<AppProvider><MedicinesPage /></AppProvider>);
    const row = (await screen.findByText('Panadol')).closest('tr')!;
    expect(row).toHaveTextContent('36.50');
    expect(screen.queryByRole('button', { name: /Import catalog & prices/ })).toBeNull();
    await u.click(within(row).getByTitle('History & Batches'));
    await waitFor(() => expect(urls.some((x) => x.includes('/api/medicines/5/history'))).toBe(true));
    expect(screen.queryByTestId('price-history')).toBeNull();
    expect(urls.some((x) => x.includes('/price-history'))).toBe(false);
  });

  it('the import button opens the import screen and Back returns to the list', async () => {
    setup('pharmacist');
    const u = userEvent.setup();
    render(<AppProvider><MedicinesPage /></AppProvider>);
    await screen.findByText('Panadol');
    await u.click(screen.getByRole('button', { name: /Import catalog & prices/ }));
    expect(await screen.findByText('Import catalog and official prices')).toBeTruthy();
    await u.click(screen.getByRole('button', { name: 'Back to medicines' }));
    expect(await screen.findByText('Panadol')).toBeTruthy();
  });
});
