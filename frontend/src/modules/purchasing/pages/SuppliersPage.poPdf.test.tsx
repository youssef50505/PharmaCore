import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

/* The purchase order PDF existed as an endpoint with no caller: the paper that goes to the supplier could not be
   printed from the app at all (#1829). */

const user = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const SUP = { id: 1, name_en: 'Acme', name_ar: 'أكمي', phone: '0100', email: '', address: '', payment_terms: 'Net 30', balance_due: 0, is_active: true };
const PO = { id: 7, po_number: 'PO-2026-0103', supplier_id: 1, supplier_name_en: 'Acme', supplier_name_ar: 'أكمي', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', status: 'pending', approval_status: 'approved', total_amount: 600, paid_amount: 0, tax_amount: null, order_date: '2026-12-07', items: [] };

function stub() {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  URL.createObjectURL = vi.fn(() => 'blob:x');
  URL.revokeObjectURL = vi.fn();
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/pdf')) return Promise.resolve(new Response('%PDF-1.4', { status: 200, headers: { 'content-type': 'application/pdf' } }));
    if (url.includes('/api/purchases')) return Promise.resolve(res(200, [PO]));
    if (url.includes('/api/suppliers')) return Promise.resolve(res(200, [SUP]));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><SuppliersPage /></AppProvider>);
  return calls;
}

describe('the purchase order can be printed as a PDF', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('downloads the order from its card', async () => {
    const calls = stub();
    expect(await screen.findByText('PO-2026-0103')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /PDF/ }));
    await waitFor(() => expect(calls.some((u) => u.includes('/api/purchases/7/pdf'))).toBe(true));
  });
});
