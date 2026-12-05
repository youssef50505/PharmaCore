/**
 * The valuation card counts whole boxes plus the fraction of an opened box, so the number is a box
 * equivalent. Its label comes from what the API says the number is, never from a constant: with the
 * field the card says "boxes equivalent", without it the card claims no unit at all.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Person', full_name_ar: 'شخص', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const batch = { id: 1, medicine_id: 101, branch_id: 1, batch_number: 'B1', quantity: 10, purchase_price: 5, selling_price: 9, expiry_date: '2027-01-01', days_left: 30, status: 'active', medicine_name_en: 'Med 1', medicine_name_ar: 'دواء 1', branch_name_en: 'Main', branch_name_ar: 'الرئيسي' };

const mount = (lang: 'en' | 'ar', valuation: Record<string, any>) => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, { valuation, batches: [batch], batches_total: 1, reorder_suggestions: [], movements: [] }));
    return Promise.resolve(json(200, []));
  }));
  return render(<AppProvider><InventoryPage /></AppProvider>);
};

describe('Inventory valuation card unit', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('labels the count as a box equivalent when the API says so', async () => {
    mount('en', { total_active_units: 3, total_active_units_unit: 'box_equivalent', total_batches: 1, retail_value: 27 });
    expect(await screen.findByText('Total stock (boxes equivalent)')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
  });

  it('claims no unit when the API sends none', async () => {
    mount('en', { total_active_units: 3, total_batches: 1, retail_value: 27 });
    expect(await screen.findByText('Total stock')).toBeInTheDocument();
    expect(screen.queryByText(/boxes equivalent/)).not.toBeInTheDocument();
  });

  it('says the same in Arabic', async () => {
    mount('ar', { total_active_units: 3, total_active_units_unit: 'box_equivalent', total_batches: 1, retail_value: 27 });
    expect(await screen.findByText('إجمالي المخزون (ما يعادل العبوات)')).toBeInTheDocument();
  });
});
