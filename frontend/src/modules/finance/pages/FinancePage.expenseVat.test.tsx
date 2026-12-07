import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };

function setup() {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/expenses') && init?.method === 'POST') return Promise.resolve(json(200, { id: 2, amount: 1140 }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, branches: [], expenses: [] }));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return calls;
}
const posts = (calls: { url: string; init?: any }[]) => calls.filter((c) => c.init?.method === 'POST' && c.url.includes('/api/finance/expenses'));

// The VAT is inside the amount: the screen says what will be a cost, and sends the tax as the number the books use,
// so the ledger can book the net to the expense account and the tax against the VAT payable (#2075).
describe('FinancePage expense VAT', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows the net cost and sends the VAT inside a 1,140.00 bill', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const calls = setup();
    const desc = await screen.findByLabelText('Description');
    fireEvent.change(desc, { target: { value: 'electricity bill' } });
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '1140' } });
    fireEvent.change(screen.getByLabelText('VAT inside the amount'), { target: { value: '140' } });
    // what the books will charge to the expense, before anything is saved
    expect((await screen.findByTestId('expense-net')).textContent).toMatch(/1,000\.00/);

    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    const body = JSON.parse(posts(calls)[0].init.body);
    expect(body.amount).toBe(1140);
    expect(body.tax_amount).toBe(140);
  });

  it('refuses a VAT bigger than the amount and posts nothing', async () => {
    const calls = setup();
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'فاتورة كهرباء' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '1140' } });
    fireEvent.change(screen.getByLabelText('الضريبة جوه المبلغ'), { target: { value: '1200' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText('الضريبة مينفعش تكون أكبر من المبلغ.')).toBeInTheDocument();
    expect(posts(calls)).toHaveLength(0);
  });
});
