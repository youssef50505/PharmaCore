import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { StockLedgerPage } from '@/modules/inventory/pages/StockLedgerPage';

/* The ledger is an inspection document, and its CSV endpoint had no caller: an inspector asking "where did this
   movement come from" had nothing to take away (#1773 family, main's call). */

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const REPORT = { unit: 'tablet', date_from: '2026-12-01', date_to: '2026-12-07', total: 0, rows: [], totals: {} };

describe('the stock ledger can be taken away as a file', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    vi.restoreAllMocks();
  });

  it('exports the period on screen, with the search the reader typed', async () => {
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      calls.push(url);
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (url.includes('/export')) return Promise.resolve(new Response('a,b', { status: 200, headers: { 'content-type': 'text/csv' } }));
      return Promise.resolve(res(200, REPORT));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    await userEvent.type(await screen.findByLabelText(/Search medicine/), 'panadol');
    await userEvent.click(screen.getByRole('button', { name: /Export CSV/ }));
    await waitFor(() => expect(calls.some((u) => u.includes('/api/inventory/stock-ledger/export?'))).toBe(true));
    const call = calls.find((u) => u.includes('/stock-ledger/export?'))!;
    expect(call).toContain('date_from=');
    expect(call).toContain('date_to=');
    expect(call).toContain('q=panadol');
  });

  it('says it in Arabic too', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      return Promise.resolve(res(200, REPORT));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    expect(await screen.findByRole('button', { name: /تصدير CSV/ })).toBeInTheDocument();
  });
});
