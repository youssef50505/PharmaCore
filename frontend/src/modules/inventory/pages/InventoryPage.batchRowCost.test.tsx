/**
 * The batch row's cost is the server's number, not the screen's arithmetic.
 *
 * A batch holds whole boxes PLUS the loose tablets of an opened box, priced pro-rata per box - the rule the
 * valuation card and the expirations page already use. The row used to multiply quantity * purchase_price itself,
 * so 2 boxes + 5 loose tablets printed EGP 200.00 while the card above it counted EGP 250.00, and a batch whose
 * boxes were all opened printed EGP 0.00 for stock that is physically on the shelf.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Person', full_name_ar: 'شخص', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const batch = {
  id: 1, medicine_id: 101, branch_id: 1, batch_number: 'B1', quantity: 2, loose_units: 5, units_per_box: 10,
  purchase_price: 100, selling_price: 150, cost_value: 250, expiry_date: '2027-01-01', days_left: 30, status: 'active',
  medicine_name_en: 'Med 1', medicine_name_ar: 'دواء 1', branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
};

const mount = (row: Record<string, any>, lang: 'en' | 'ar' = 'en') => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/inventory/overview')) {
      return Promise.resolve(json(200, {
        valuation: { total_active_units: 2, total_active_units_unit: 'box_equivalent', total_batches: 1, retail_value: 375 },
        batches: [row], batches_total: 1, reorder_suggestions: [], movements: [],
      }));
    }
    return Promise.resolve(json(200, []));
  }));
  return render(<AppProvider><InventoryPage /></AppProvider>);
};

describe('InventoryPage batch row cost', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('prints the cost the API sent, loose tablets included', async () => {
    mount(batch);
    expect(await screen.findByText('EGP 250.00')).toBeTruthy();
    expect(screen.getByText(/\+ 5/)).toBeTruthy();
    expect(screen.getByText(/tablets/)).toBeTruthy();
  });

  it('never does the multiplication itself', async () => {
    mount(batch);
    await screen.findByText('EGP 250.00');
    // 2 boxes x 100 is what the screen used to print, and it is wrong: the opened box holds five more tablets
    expect(screen.queryByText('EGP 200.00')).toBeNull();
  });

  it('drops the column when the API sends no cost (a role that cannot see it)', async () => {
    const { cost_value, purchase_price, ...withoutCost } = batch;
    mount(withoutCost);
    await screen.findByText('Med 1');
    expect(screen.queryByText('Cost Value')).toBeNull();
    // the valuation cards above still show money; the row itself carries none
    const rowCells = Array.from(document.querySelectorAll('tbody td')).map((td) => td.textContent || '');
    expect(rowCells.some((t) => t.includes('EGP'))).toBe(false);
  });
});
