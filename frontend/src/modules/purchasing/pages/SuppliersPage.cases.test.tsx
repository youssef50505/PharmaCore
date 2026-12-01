import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

const mkUser = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const res = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });
const BRANCH = { id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B', address: '', phone: '', manager_name: '', is_main: true, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 };
const PO = (over: Record<string, unknown> = {}) => ({
  id: 21, po_number: 'PO-21', status: 'pending', approval_status: 'approved', supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا',
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', order_date: '2026-11-30', total_amount: 500, paid_amount: 0, items: [], ...over,
});
const SUPPLIERS = [
  { id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا', is_active: true, balance_due: 0, po_count: 1, total_purchased: 500 },
  { id: 8, name_en: 'Dormant Pharma', name_ar: 'دورمنت', is_active: false, balance_due: 0, po_count: 0, total_purchased: 0 },
];

function setup(role: string, orders: any[], opts: { lang?: string; total?: number; cancel?: () => Response } = {}) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', opts.lang || 'en');
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, mkUser(role)));
    if (url.includes('/cancel')) return Promise.resolve(opts.cancel ? opts.cancel() : res(200, { status: 'cancelled', reversed_value: 0 }));
    if (url.includes('/api/branches')) return Promise.resolve(res(200, [BRANCH]));
    if (url.includes('/api/suppliers')) return Promise.resolve(res(200, SUPPLIERS));
    if (url.includes('/payables-aging')) return Promise.resolve(res(200, { as_of: '2026-12-01', overdue_total: 0, suppliers: [] }));
    if (url.includes('/api/purchases')) return Promise.resolve(res(200, orders, { 'X-Total-Count': String(opts.total ?? orders.length) }));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><SuppliersPage /></AppProvider>);
  return calls;
}

describe('SuppliersPage orders list', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows a pending order with Receive and, for a pharmacist, Cancel', async () => {
    setup('pharmacist', [PO()]);
    expect(await screen.findByText('PO-21')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Receive into Stock/ })).toBeEnabled();
    expect(screen.getByRole('button', { name: /Cancel PO/ })).toBeInTheDocument();
  });

  it('hides Cancel PO from an assistant but still lets them receive', async () => {
    setup('assistant', [PO()]);
    await screen.findByText('PO-21');
    expect(screen.queryByRole('button', { name: /Cancel PO/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Receive into Stock/ })).toBeInTheDocument();
  });

  it('offers no Receive or Cancel on received and cancelled orders', async () => {
    setup('admin', [PO({ id: 1, po_number: 'PO-R', status: 'received' }), PO({ id: 2, po_number: 'PO-C', status: 'cancelled' })]);
    await screen.findByText('PO-R');
    expect(screen.getByText('PO-C')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Receive into Stock/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Cancel PO/ })).not.toBeInTheDocument();
  });

  it('does not show the awaiting-approval badge on a cancelled order', async () => {
    setup('admin', [PO({ status: 'cancelled', approval_status: 'awaiting_approval' })]);
    await screen.findByText('PO-21');
    expect(screen.queryByText('Awaiting approval')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  });

  it('says how many orders are shown when the list is paged', async () => {
    setup('admin', [PO()], { total: 450 });
    expect(await screen.findByText(/Showing 1 of 450 orders/)).toBeInTheDocument();
  });

  it('shows Arabic status and button labels in Arabic mode', async () => {
    setup('admin', [PO({ status: 'partial' })], { lang: 'ar' });
    await screen.findByText('PO-21');
    expect(screen.getByText('استلام جزئي')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /استلام وإضافة للمخزون/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /إلغاء الأمر/ })).toBeInTheDocument();
  });

  it('cancels through the API with POST when the user confirms', async () => {
    vi.stubGlobal('confirm', vi.fn(() => true));
    const calls = setup('admin', [PO()]);
    await userEvent.click(await screen.findByRole('button', { name: /Cancel PO/ }));
    const hit = () => calls.some((c) => c.url.includes('/api/purchases/21/cancel') && c.init?.method === 'POST');
    await vi.waitFor(() => expect(hit()).toBe(true));
  });
});
