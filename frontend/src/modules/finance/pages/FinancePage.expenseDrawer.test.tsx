import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

/**
 * #1990: the expense form never sent a drawer, so a cash expense recorded from the screen with more than one drawer
 * open stayed outside every shift for good - it showed up only as "cash expenses outside any shift" in the day's
 * closing, with no expense and no person behind the number. The form now names the drawer: it preselects the only open
 * one, and refuses to guess when there are two.
 */
const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };

function setup(shifts: any[]) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/expenses') && init?.method === 'POST') return Promise.resolve(json(200, { id: 2, amount: 500 }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, branches: [], expenses: [] }));
    if (url.includes('/api/shifts')) return Promise.resolve(json(200, shifts));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return calls;
}

const posts = (calls: { url: string; init?: any }[]) => calls.filter((c) => c.url.includes('/api/finance/expenses') && c.init?.method === 'POST');

describe('FinancePage expense drawer', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('names the only open drawer without asking, so the expense lands in a shift', async () => {
    const calls = setup([{ id: 7, status: 'open', branch_id: 1, responsible: 'سارة' }]);
    // the drawer list arrives from its own request after the first paint: wait for it, not for a fixed delay
    await screen.findByRole('option', { name: /#7/ });
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    expect(JSON.parse(posts(calls)[0].init.body).shift_id).toBe(7);
  });

  it('refuses to guess between two open drawers and records nothing', async () => {
    const calls = setup([
      { id: 7, status: 'open', branch_id: 1, responsible: 'سارة' },
      { id: 8, status: 'open', branch_id: 1, responsible: 'محمد' },
    ]);
    await screen.findByRole('option', { name: /#8/ });
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText('في أكتر من درج مفتوح. اختار الدرج اللي اتدفع منه الكاش.')).toBeInTheDocument();
    expect(posts(calls)).toHaveLength(0);

    // and once the person names the drawer, it goes in the body
    fireEvent.change(screen.getByLabelText('الدرج'), { target: { value: '8' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    expect(JSON.parse(posts(calls)[0].init.body).shift_id).toBe(8);
  });

  it('leaves the drawer empty when the branch has none open: the money went to the safe', async () => {
    const calls = setup([]);
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    expect(JSON.parse(posts(calls)[0].init.body).shift_id).toBeNull();
  });
});
