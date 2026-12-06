import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { TransfersPage } from '@/modules/inventory/pages/TransfersPage';

// A lot whose boxes are all opened still holds tablets, and a branch may need to send them on. The ship form used to
// count boxes only, so those tablets could not move; the unit now travels with the request and the list says which
// unit each row's quantity is in.
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BRANCHES = [
  { id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'MN', is_active: true },
  { id: 2, name_en: 'Second', name_ar: 'التاني', code: 'SC', is_active: true },
];
const TRANSIT = [
  { id: 9, transfer_number: 'TR-1', status: 'in_transit', from_branch_id: 1, from_branch_en: 'Main', from_branch_ar: 'الرئيسي', to_branch_id: 2, to_branch_en: 'Second', to_branch_ar: 'التاني', medicine_name_en: 'Amoxil', medicine_name_ar: 'أموكسيل', quantity: 25, unit: 'tablet', notes: '', created_at: '2026-12-05T10:00:00', batches: [] },
];

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

describe('TransfersPage ships tablets too', () => {
  beforeEach(() => localStorage.clear());

  it('sends the chosen unit and reads the list in that unit', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    const posts: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === 'POST' && String(url).includes('/api/transfers/ship')) {
        posts.push(String(init.body));
        return Promise.resolve(j(200, { transfer_number: 'TR-2' }));
      }
      if (url.includes('/api/transfers/in-transit')) return Promise.resolve(j(200, TRANSIT));
      if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
      if (url.includes('/api/branches')) return Promise.resolve(j(200, BRANCHES));
      if (url.includes('/api/medicines')) return Promise.resolve(j(200, [{ id: 5, name_en: 'Amoxil', name_ar: 'أموكسيل', barcode: '5' }]));
      return Promise.resolve(j(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><TransfersPage /></AppProvider>);
    await screen.findByText(/TR-1/);
    expect(screen.getByText(/25\s*tablets/)).toBeTruthy();
    await user.selectOptions(screen.getByLabelText('Unit'), 'tablet');
    await user.type(screen.getByLabelText('Find medicine'), 'Amoxil');
    await user.selectOptions(await screen.findByRole('combobox', { name: /Medicine/ }), '5');
    await user.click(screen.getByRole('button', { name: /Ship stock/ }));
    await vi.waitFor(() => expect(posts.length).toBe(1));
    expect(JSON.parse(posts[0])).toMatchObject({ medicine_id: 5, unit: 'tablet' });
  });

  it('turns Arabic-Indic digits into ASCII while the pharmacist types', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    const posts: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === 'POST' && String(url).includes('/api/transfers/ship')) {
        posts.push(String(init.body));
        return Promise.resolve(j(200, { transfer_number: 'TR-3' }));
      }
      if (url.includes('/api/transfers/in-transit')) return Promise.resolve(j(200, TRANSIT));
      if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
      if (url.includes('/api/branches')) return Promise.resolve(j(200, BRANCHES));
      if (url.includes('/api/medicines')) return Promise.resolve(j(200, [{ id: 5, name_en: 'Amoxil', name_ar: 'أموكسيل', barcode: '5' }]));
      return Promise.resolve(j(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><TransfersPage /></AppProvider>);
    await screen.findByText(/TR-1/);
    const qty = screen.getByLabelText(/Quantity/) as HTMLInputElement;
    await user.clear(qty);
    await user.type(qty, '٥');
    // a pharmacist typing on an Arabic keyboard sees the digit the request will carry, not a glyph they must trust
    expect(qty.value).toBe('5');
    await user.type(screen.getByLabelText('Find medicine'), 'Amoxil');
    await user.selectOptions(await screen.findByRole('combobox', { name: /Medicine/ }), '5');
    await user.click(screen.getByRole('button', { name: /Ship stock/ }));
    await vi.waitFor(() => expect(posts.length).toBe(1));
    expect(JSON.parse(posts[0]).quantity).toBe(5);
  });
});
