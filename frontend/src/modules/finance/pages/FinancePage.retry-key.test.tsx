import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };
const keyOf = (init: any) => String(new Headers(init.headers).get('Idempotency-Key'));

// The network drops after the server saved the expense: the person sees an error and taps Save again.
// The second request must carry the same Idempotency-Key so the server does not record the expense twice.
describe('FinancePage expense retry after a dropped connection', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });
  function setup() {
    const writes: any[] = [];
    let failed = false;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/finance/expenses') && init?.method === 'POST') {
        writes.push({ url, init });
        if (!failed) { failed = true; return Promise.reject(new TypeError('Failed to fetch')); }
        return Promise.resolve(json(200, { id: 2, amount: 450.5 }));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
      if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, branches: [], expenses: [] }));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><FinancePage /></AppProvider>);
    return writes;
  }
  it('reuses the Idempotency-Key when Save is tapped again after a network failure', async () => {
    const writes = setup();
    const desc = await screen.findByLabelText('Description');
    fireEvent.change(desc, { target: { value: 'Electricity' } });
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '450.5' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(writes).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole('button', { name: /Save Expense/i })).toBeEnabled());
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(keyOf(writes[1].init)).toBe(keyOf(writes[0].init));
  });
  it('mints a new key for the next expense once the first one is confirmed', async () => {
    const writes = setup();
    const desc = await screen.findByLabelText('Description');
    fireEvent.change(desc, { target: { value: 'Electricity' } });
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '120' } });  // the amount box opens empty (#1868)
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(writes).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole('button', { name: /Save Expense/i })).toBeEnabled());
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(writes).toHaveLength(2));
    await waitFor(() => expect(screen.getByLabelText('Description')).toHaveValue(''));
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Electricity' } });
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '500' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(writes).toHaveLength(3));
    expect(keyOf(writes[2].init)).not.toBe(keyOf(writes[1].init));
  });
});
