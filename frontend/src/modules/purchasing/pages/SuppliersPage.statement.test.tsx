import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

// A supplier whose balance is partly a first-day opening balance must show that figure on the statement, otherwise
// "purchased 0.00, paid 0.00, balance due 4,300.00" reads as a bug to the owner.
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', contact_person: '', phone: '', address: '', payment_terms: 'Net 30', balance_due: 4300, is_active: true };

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

const BASE_STATEMENT = {
  supplier_id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', payment_terms: 'Net 30', is_active: true,
  balance_due: 4300, credit_available: 0, total_purchased: 0, total_paid: 0, purchase_orders: [], payments: [],
};

function mockFetch(statement: Record<string, unknown>) {
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
    if (url.includes('/api/branches')) return Promise.resolve(j(200, []));
    if (url.includes('/api/notifications')) return Promise.resolve(j(200, []));
    if (url.includes('/statement')) return Promise.resolve(j(200, statement));
    if (url.includes('/price-history') || url.includes('/credit-notes') || url.includes('/returnable-batches')) return Promise.resolve(j(200, []));
    if (url.includes('/api/suppliers')) return Promise.resolve(j(200, [SUPPLIER]));
    if (url.includes('/api/purchases')) return Promise.resolve(j(200, []));
    return Promise.resolve(j(200, []));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

describe('SuppliersPage statement', () => {
  beforeEach(() => localStorage.clear());

  it('shows the opening balance in Arabic so the balance due adds up', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch({ ...BASE_STATEMENT, opening_balance: 4300, other_adjustments: 0 });
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /الموردون والمديونيات/ }));
    await user.click(await screen.findByRole('button', { name: /كشف حساب/ }));
    const note = await screen.findByRole('note', { name: /تفصيل الرصيد/ });
    expect(note.textContent).toContain('رصيد افتتاحي');
    expect(note.textContent).toContain('٤٬٣٠٠');
  });

  it('names a hand-typed balance as the balance carried on the account, in English', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch({ ...BASE_STATEMENT, opening_balance: 0, other_adjustments: 4300 });
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    await user.click(await screen.findByRole('button', { name: /Statement/ }));
    const note = await screen.findByRole('note', { name: /Balance breakdown/i });
    expect(note.textContent).toMatch(/Balance carried on the supplier account/i);
    expect(note.textContent).toContain('4,300');
    // the printed sum is written left to right even inside an RTL sheet, or bidi shows it backwards
    await user.click(await screen.findByTestId('print-statement'));
    expect((await screen.findByTestId('statement-arith')).getAttribute('dir')).toBe('ltr');
  });
});
