import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

// the API reports both numbers with their unit; an opened box is 0 boxes plus its loose tablets
const opened = {
  id: 21, medicine_id: 21, batch_number: 'OPEN-1', quantity: 0, unit: 'box', loose_units: 5, loose_unit: 'tablet',
  units_per_box: 30, expiry_date: '2026-01-01', days_left: -3, medicine_name_en: 'Opened Box Med',
  medicine_name_ar: 'علبة مفتوحة', barcode: 'QBX1', supplier_name: 'S', status: 'expired',
};
const whole = {
  id: 22, medicine_id: 22, batch_number: 'WHOLE-1', quantity: 4, unit: 'box', loose_units: 0, loose_unit: 'tablet',
  units_per_box: 30, expiry_date: '2026-01-01', days_left: -1, medicine_name_en: 'Whole Box Med',
  medicine_name_ar: 'علبة كاملة', barcode: 'QBX2', supplier_name: 'S', status: 'expired',
};

const mount = (lang: 'en' | 'ar') => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/expirations')) {
      return Promise.resolve(json(200, { counts: { expired: 2 }, buckets: { expired: [opened, whole], critical_30: [], warning_90: [], safe: [] } }));
    }
    return Promise.resolve(json(200, []));
  }));
  return render(<AppProvider><ExpirationsPage /></AppProvider>);
};

const rowOf = async (name: string) => (await screen.findByText(name)).closest('tr') as HTMLElement;

describe('Expirations quantity carries its unit', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('an opened box reads as its loose tablets, never as nothing', async () => {
    mount('en');
    const openedRow = await rowOf('Opened Box Med');
    expect(within(openedRow).getByText(/0\s*boxes/)).toBeInTheDocument();
    expect(within(openedRow).getByText(/\+\s*5\s*tablets/)).toBeInTheDocument();
  });

  it('an intact box reads in boxes and shows no loose line', async () => {
    mount('en');
    const wholeRow = await rowOf('Whole Box Med');
    expect(within(wholeRow).getByText(/4\s*boxes/)).toBeInTheDocument();
    expect(within(wholeRow).queryByText(/tablets/)).not.toBeInTheDocument();
  });

  it('the header names both units and the words come from the API unit', async () => {
    mount('en');
    await screen.findByText('Opened Box Med');
    expect(screen.getByText(/Qty \(boxes \+ tablets\)/)).toBeInTheDocument();
  });

  it('the Arabic page says علب and أقراص', async () => {
    mount('ar');
    const openedRow = await rowOf('علبة مفتوحة');
    const qtyCell = Array.from(openedRow.querySelectorAll('td')).map((td) => td.textContent || '').find((t) => t.includes('أقراص'));
    expect(qtyCell).toContain('علب');
    expect(qtyCell).toContain('أقراص');
  });
});
