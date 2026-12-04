import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const row = (i: number) => ({
  id: i, etag: `"e${i}"`, code: String(i), name_en: `Customer ${i}`, name_ar: '', phone: `0100000${i}`, email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0,
});

/** A shop with 105 customers: the endpoint answers 100 rows for the first page and 5 for the second. */
function setup(total = 105) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/customers')) {
      calls.push(url);
      const q = new URL(url, 'http://x');
      const offset = Number(q.searchParams.get('offset') || 0);
      const limit = Number(q.searchParams.get('limit') || 100);
      const rows = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => row(offset + i + 1));
      return Promise.resolve(json(200, rows));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
  return calls;
}

describe('CustomersPage paging', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('asks for one page at a time and keeps the offset', async () => {
    const calls = setup(105);
    expect(await screen.findByText('Customer 1')).toBeInTheDocument();
    await waitFor(() => expect(calls.some((u) => u.includes('offset=0') && u.includes('limit=100'))).toBe(true));
    expect(screen.queryByText('Customer 105')).toBeNull();
  });

  it('shows a Show more button while customers are left and loads them', async () => {
    setup(105);
    const more = await screen.findByRole('button', { name: 'Show more' });
    await userEvent.click(more);
    expect(await screen.findByText('Customer 105')).toBeInTheDocument();
    expect(screen.getByText('Customer 1')).toBeInTheDocument();
  });

  it('drops the button once the last page is short', async () => {
    setup(105);
    await userEvent.click(await screen.findByRole('button', { name: 'Show more' }));
    await screen.findByText('Customer 105');
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull());
  });

  it('has no Show more button when everything fits in one page', async () => {
    setup(3);
    expect(await screen.findByText('Customer 3')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull();
  });

  it('says it in Arabic when the screen is Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup(105);
    expect(await screen.findByRole('button', { name: 'عرض المزيد' })).toBeInTheDocument();
  });
});
