import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

const mkUser = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const res = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });
const BRANCH = { id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B', address: '', phone: '', manager_name: '', is_main: true, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 };
const SUPPLIERS = [
  { id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا', is_active: true, balance_due: 0, po_count: 1, total_purchased: 500 },
  { id: 8, name_en: 'Dormant Pharma', name_ar: 'دورمنت', is_active: true, balance_due: 0, po_count: 0, total_purchased: 0 },
];

/** The supplier list is one page; when the pharmacy has more suppliers than the page holds the page must say
 *  so and the search must be how the rest is reached, not a silent cut. */
function setup(opts: { lang?: string; total?: number; withBalance?: number; payables?: number; role?: string; emptyOnSearch?: boolean } = {}) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', opts.lang || 'en');
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, mkUser(opts.role || 'admin')));
    if (url.includes('/api/branches')) return Promise.resolve(res(200, [BRANCH]));
    if (url.includes('/api/suppliers/payables-summary')) return Promise.resolve(res(200, { suppliers_with_balance: opts.withBalance ?? SUPPLIERS.length, total_outstanding: opts.payables ?? 0 }));
    if (url.includes('/api/suppliers')) {
      const rows = opts.emptyOnSearch && url.includes('q=') ? [] : SUPPLIERS;
      return Promise.resolve(res(200, rows, { 'X-Total-Count': String(rows.length ? (opts.total ?? SUPPLIERS.length) : 0) }));
    }
    if (url.includes('/payables-aging')) return Promise.resolve(res(200, { as_of: '2026-12-01', overdue_total: 0, suppliers: [] }));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><SuppliersPage /></AppProvider>);
  return calls;
}

describe('SuppliersPage supplier list cap', () => {
  it('says how many suppliers are shown when the page is not the whole list', async () => {
    setup({ total: 2400 });
    await userEvent.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    expect(await screen.findByTestId('suppliers-cap-note')).toHaveTextContent('Showing 2 of 2,400');
    expect(screen.getByTestId('suppliers-cap-note')).toHaveTextContent('search to reach the rest');
  });

  it('shows no cap note when the page holds every supplier', async () => {
    setup();
    await userEvent.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    await screen.findByText('Ibnsina');
    expect(screen.queryByTestId('suppliers-cap-note')).not.toBeInTheDocument();
  });

  it('sends the typed search to the server so the rest of the list can be reached', async () => {
    const calls = setup({ total: 2400 });
    await userEvent.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    const box = await screen.findByRole('textbox', { name: 'Search suppliers' });
    await userEvent.type(box, 'Ibnsina');
    await vi.waitFor(() => expect(calls.some((c) => c.url.includes('/api/suppliers') && c.url.includes('q=Ibnsina'))).toBe(true));
  });

  it('takes the payables total and its supplier count from the server, not from the loaded page', async () => {
    setup({ total: 2400, withBalance: 1500, payables: 1966340.82 });
    expect(await screen.findByText('Across 1,500 suppliers with a balance')).toBeInTheDocument();
    expect(await screen.findByText(/1,966,340/)).toBeInTheDocument();
  });

  it('shows a dash instead of a page-summed total to someone who is not an owner', async () => {
    setup({ role: 'pharmacist', total: 2400, withBalance: 1500, payables: 1966340.82 });
    await userEvent.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    expect(await screen.findByTestId('total-payables')).toHaveTextContent('—');
    expect(screen.queryByText(/1,966,340/)).not.toBeInTheDocument();
    expect(await screen.findByText('Ibnsina')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Search suppliers' })).toBeInTheDocument();
  });

  it('says the search found nothing instead of claiming there are no suppliers, and clears it', async () => {
    setup({ emptyOnSearch: true });
    await userEvent.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    const box = await screen.findByRole('textbox', { name: 'Search suppliers' });
    await userEvent.type(box, 'zzz');
    const empty = await screen.findByTestId('suppliers-search-empty');
    expect(empty).toHaveTextContent('No suppliers match "zzz"');
    expect(screen.queryByText('No suppliers yet')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    await vi.waitFor(() => expect(screen.getByRole('textbox', { name: 'Search suppliers' })).toHaveValue(''));
  });

  it('reads the cap note in Arabic', async () => {
    setup({ total: 2400, lang: 'ar' });
    await userEvent.click(await screen.findByRole('button', { name: /الموردون والمديونيات/ }));
    expect(await screen.findByTestId('suppliers-cap-note')).toHaveTextContent('المعروض');
  });
});
