import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

const mk = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const res = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const PO = (over = {}) => ({ id: 11, po_number: 'PO-11', status: 'pending', approval_status: 'awaiting_approval', supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', branch_name_en: 'Main', order_date: '2026-11-30', total_amount: 5000, paid_amount: 0, items: [], ...over });

function setup(role: string, po: any) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, mk(role)));
    if (url.includes('/approve')) return Promise.resolve(res(200, { id: 11, po_number: 'PO-11', approval_status: 'approved' }));
    if (url.includes('/api/branches')) return Promise.resolve(res(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B', address: '', phone: '', manager_name: '', is_main: true, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 }]));
    if (url.includes('/api/suppliers')) return Promise.resolve(res(200, [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }]));
    if (url.includes('/api/purchases')) return Promise.resolve(res(200, [po]));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><SuppliersPage /></AppProvider>);
  return calls;
}

describe('purchase order approval', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows the waiting badge, blocks receiving, and lets an admin approve', async () => {
    const calls = setup('admin', PO());
    expect(await screen.findByText('Awaiting approval')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Receive into Stock/ })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(calls.some((c) => c.url.includes('/api/purchases/11/approve') && c.init?.method === 'POST')).toBe(true);
  });

  it('does not offer Approve to a pharmacist', async () => {
    setup('pharmacist', PO());
    await screen.findByText('Awaiting approval');
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  });

  it('shows nothing extra for an approved order and keeps receiving enabled', async () => {
    setup('admin', PO({ approval_status: 'approved' }));
    await screen.findByText('PO-11');
    expect(screen.queryByText('Awaiting approval')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Receive into Stock/ })).toBeEnabled();
  });
});
