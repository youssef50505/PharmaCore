import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

// A lot whose boxes are all opened still holds tablets the supplier owns. It used to be missing from this list
// entirely (the API kept only batches with quantity > 0), and the return could only be counted in boxes, so those
// tablets were stranded. The row now reads in tablets, and the dialog asks which unit the quantity is in.
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', contact_person: '', phone: '', address: '', payment_terms: 'Net 30', balance_due: 30, is_active: true };
const STATEMENT = {
  supplier_id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', payment_terms: 'Net 30', is_active: true,
  balance_due: 30, credit_available: 0, total_purchased: 30, total_paid: 0, purchase_orders: [], payments: [],
};
const LOOSE_ONLY = [
  { batch_id: 41, batch_number: 'B-41', medicine_name_en: 'Amoxil', medicine_name_ar: 'أموكسيل', quantity: 0, unit: 'box', loose_units: 25, loose_unit: 'tablet', available_tablets: 25, expiry_date: '2027-01-01', unit_cost: 30 },
];

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

describe('SuppliersPage returns a lot left as loose tablets', () => {
  beforeEach(() => localStorage.clear());

  it('lists it in tablets and sends the unit with the return', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    const posts: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (init?.method === 'POST' && String(url).includes('/returns')) {
        posts.push(String(init.body));
        return Promise.resolve(j(200, { credit_number: 'CN-2026-0001', amount: 25, applied_to_balance: 25, unapplied_credit: 0, new_balance_due: 5, credit_available: 0 }));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
      if (url.includes('/statement')) return Promise.resolve(j(200, STATEMENT));
      if (url.includes('/returnable-batches')) return Promise.resolve(j(200, LOOSE_ONLY));
      if (url.includes('/price-history') || url.includes('/credit-notes')) return Promise.resolve(j(200, []));
      if (url.includes('/api/suppliers')) return Promise.resolve(j(200, [SUPPLIER]));
      return Promise.resolve(j(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    await user.click(await screen.findByRole('button', { name: /Statement/ }));

    const option = await screen.findByRole('option', { name: /Amoxil/ });
    expect(option.textContent).toMatch(/25\s*tablets/);
    expect(option.textContent).not.toMatch(/0\s*boxes/);

    await user.selectOptions(screen.getByLabelText('Batch'), '41');
    await user.selectOptions(screen.getByLabelText('Unit'), 'tablet');
    await user.clear(screen.getByLabelText('Quantity'));
    await user.type(screen.getByLabelText('Quantity'), '25');
    await user.type(screen.getByLabelText('Reason'), 'supplier recall');
    await user.click(screen.getByRole('button', { name: 'Return' }));

    await vi.waitFor(() => expect(posts.length).toBe(1));
    expect(JSON.parse(posts[0])).toEqual({ batch_id: 41, quantity: 25, unit: 'tablet', reason: 'supplier recall' });
  });
});
