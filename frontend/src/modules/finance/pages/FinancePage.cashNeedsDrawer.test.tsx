import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

/**
 * #1990: cash leaves a drawer. With no drawer open there is nothing to name, and only the owner may send the money to
 * the safe instead - so a non-owner's cash expense is refused before it is sent, not booked against nothing.
 */
const pharmacist = { id: 3, username: 'pharma', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'p@b.c', permissions: { pages: ['finance'] } };

function setup(shifts: any[]) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, pharmacist));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, branches: [], expenses: [] }));
    if (url.includes('/api/shifts')) return Promise.resolve(json(200, shifts));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return calls;
}

const posts = (calls: { url: string; init?: any }[]) => calls.filter((c) => c.url.includes('/api/finance/expenses') && c.init?.method === 'POST');

describe('FinancePage cash expense needs a drawer', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('refuses a cash expense from a non-owner when no drawer is open, and sends nothing', async () => {
    const calls = setup([]);
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText(/مفيش درج مفتوح يتسجل عليه الكاش ده/)).toBeInTheDocument();
    await waitFor(() => expect(posts(calls)).toHaveLength(0));
  });

  it('never offers the safe to a non-owner', async () => {
    setup([]);
    await screen.findByLabelText('الوصف');
    expect(screen.queryByRole('option', { name: 'بدون درج (الخزنة)' })).toBeNull();
  });
});
