import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { TransfersPage } from '@/modules/inventory/pages/TransfersPage';

// The goods on a transfer are worth something while they are on the road (#2516). The value is cost, so the server
// sends it only to a user who may see cost; the row has to say the figure when it is there and stay honest when it
// is not, rather than printing EGP 0.00 as if the stock were worthless.
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BRANCHES = [
  { id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'MN', is_active: true },
  { id: 2, name_en: 'Second', name_ar: 'التاني', code: 'SC', is_active: true },
];
const base = {
  status: 'in_transit', from_branch_id: 1, from_branch_en: 'Main', from_branch_ar: 'الرئيسي',
  to_branch_id: 2, to_branch_en: 'Second', to_branch_ar: 'التاني', notes: '',
  created_at: '2026-12-05T10:00:00', batches: [],
};
const TRANSIT = [
  { ...base, id: 9, transfer_number: 'TR-9', medicine_name_en: 'Amoxil', medicine_name_ar: 'أموكسيل', quantity: 2, unit: 'box', quantity_boxes: 2, value: 80 },
  { ...base, id: 10, transfer_number: 'TR-10', medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity: 1, unit: 'box', quantity_boxes: 1, value: null },
];

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

describe('TransfersPage shows what the goods on the road are worth', () => {
  beforeEach(() => localStorage.clear());

  it('prints the value the server sends and a dash where it sends none', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/transfers/in-transit')) return Promise.resolve(j(200, TRANSIT));
      if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
      if (url.includes('/api/branches')) return Promise.resolve(j(200, BRANCHES));
      if (url.includes('/api/medicines')) return Promise.resolve(j(200, []));
      return Promise.resolve(j(200, []));
    }));
    render(<AppProvider><TransfersPage /></AppProvider>);
    await screen.findByText(/TR-9/);
    const priced = screen.getByText('Amoxil').closest('tr') as HTMLElement;
    expect(within(priced).getByText('EGP 80.00')).toBeTruthy();
    const hidden = screen.getByText('Panadol').closest('tr') as HTMLElement;
    expect(within(hidden).getByText('—')).toBeTruthy();
    expect(screen.queryByText('EGP 0.00')).toBeNull();
  });
});
