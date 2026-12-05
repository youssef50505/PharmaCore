import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

// The return-to-supplier dialog lists what can go back. It showed a bare number, so the owner could not tell whether
// "4" meant boxes or tablets; the batch row now carries its unit from the API.
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', contact_person: '', phone: '', address: '', payment_terms: 'Net 30', balance_due: 0, is_active: true };
const STATEMENT = {
  supplier_id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', payment_terms: 'Net 30', is_active: true,
  balance_due: 0, credit_available: 0, total_purchased: 0, total_paid: 0, purchase_orders: [], payments: [],
};
const BATCHES = [
  { batch_id: 31, batch_number: 'B-31', medicine_name_en: 'Amoxil', medicine_name_ar: 'أموكسيل', quantity: 4, unit: 'box', loose_units: 0, loose_unit: 'tablet', expiry_date: '2027-01-01', unit_cost: 10 },
];

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

describe('SuppliersPage return-to-supplier list carries units', () => {
  beforeEach(() => localStorage.clear());

  it('a returnable batch reads in boxes', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
      if (url.includes('/statement')) return Promise.resolve(j(200, STATEMENT));
      if (url.includes('/returnable-batches')) return Promise.resolve(j(200, BATCHES));
      if (url.includes('/price-history') || url.includes('/credit-notes')) return Promise.resolve(j(200, []));
      if (url.includes('/api/suppliers')) return Promise.resolve(j(200, [SUPPLIER]));
      return Promise.resolve(j(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    await user.click(await screen.findByRole('button', { name: /Statement/ }));
    const option = await screen.findByRole('option', { name: /Amoxil/ });
    expect(option.textContent).toMatch(/4\s*boxes/);
  });
});
