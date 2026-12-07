import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };
const summary = (expenses: any[]) => ({
  pnl: {}, payment_breakdown: {}, expense_breakdown: {}, branches: [], by_branch: [], daily: [], expenses,
});
const EXP = { id: 1, expense_date: '2026-11-27', branch_id: 1, branch_name_en: 'Main', category: 'rent', description: 'إيجار نوفمبر', payment_method: 'cash', amount: 1000 };

function setup(expenses: any[], extra?: (url: string, init?: any) => Response | undefined) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    const o = extra?.(url, init);
    if (o) return Promise.resolve(o);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, summary(expenses)));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return calls;
}

describe('FinancePage expenses (Arabic)', () => {
  beforeEach(() => {
    // recharts' ResponsiveContainer needs it; jsdom has none
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows the first-run empty state when there are no expenses at all', async () => {
    setup([]);
    expect(await screen.findByText(/لسه مفيش مصروفات/)).toBeInTheDocument();
  });

  it('shows a filter-specific empty state with a clear button', async () => {
    setup([EXP]);
    await screen.findByText('إيجار نوفمبر');
    await userEvent.type(screen.getByLabelText('بحث في الوصف'), 'لا يوجد');
    expect(await screen.findByText('مفيش مصروفات مطابقة للفلتر ده')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'مسح الفلتر' }));
    expect(await screen.findByText('إيجار نوفمبر')).toBeInTheDocument();
  });

  it('refuses a blank description and a zero amount without calling the server', async () => {
    const calls = setup([EXP]);
    await screen.findByText('إيجار نوفمبر');
    const desc = screen.getByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: '   ' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText('اكتب وصف للمصروف.')).toBeInTheDocument();
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '0' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText('اكتب مبلغ صحيح (0.01 أو أكتر).')).toBeInTheDocument();
    expect(calls.some((c) => c.init?.method === 'POST')).toBe(false);
  });

  it('sends a valid expense once, trimmed, even on a double submit', async () => {
    const calls = setup([EXP], (url, init) => (url.includes('/api/finance/expenses') && init?.method === 'POST' ? json(200, { id: 2, amount: 0.01 }) : undefined));
    await screen.findByText('إيجار نوفمبر');
    const desc = screen.getByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: '  مياه  ' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '0.01' } });
    fireEvent.submit(desc.closest('form')!);
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(calls.filter((c) => c.init?.method === 'POST').length).toBeGreaterThan(0));
    const posts = calls.filter((c) => c.init?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0].init.body)).toMatchObject({ amount: 0.01 });
    expect(await screen.findByText('تم تسجيل المصروف')).toBeInTheDocument();
  });

  it('shows the server Arabic error as a toast when saving fails', async () => {
    setup([EXP], (url, init) => (init?.method === 'POST' && url.includes('/api/finance/expenses') ? json(400, { detail: 'هذا الفرع موقوف.' }) : undefined));
    await screen.findByText('إيجار نوفمبر');
    const desc = screen.getByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'مياه' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '500' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText('هذا الفرع موقوف.')).toBeInTheDocument();
  });

  it('explains a closed accounting month when saving an expense is refused', async () => {
    setup([EXP], (url, init) => (init?.method === 'POST' && url.includes('/api/finance/expenses') ? json(409, { detail: { code: 'period_closed', message: 'closed' } }) : undefined));
    await screen.findByText('إيجار نوفمبر');
    const desc = screen.getByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'مياه' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '500' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText(/الشهر المحاسبي ده مقفول/)).toBeInTheDocument();
  });

  it('accepts an amount typed with Arabic-Indic digits', async () => {
    const calls = setup([EXP], (url, init) => (url.includes('/api/finance/expenses') && init?.method === 'POST' ? json(200, { id: 3 }) : undefined));
    await screen.findByText('إيجار نوفمبر');
    const desc = screen.getByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'مياه' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '٤٥٠٫٥' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.init?.method === 'POST');
    expect(JSON.parse(post!.init.body)).toMatchObject({ amount: 450.5 });
    expect(await screen.findByText('تم تسجيل المصروف')).toBeInTheDocument();
  });

  it('shows the expense date localized instead of raw ISO', async () => {
    setup([EXP]);
    const row = (await screen.findByText('إيجار نوفمبر')).closest('tr')!;
    // ar-EG formats with RLM marks around the slashes; strip them for the comparison
    expect(row.textContent!.replace(/[‎‏‎]/g, '')).toContain('٢٧/١١/٢٠٢٦');
    expect(row.textContent).not.toContain('2026-11-27');
  });

  it('offers purchase and backup in the ledger filter', async () => {
    setup([EXP]);
    await screen.findByText('إيجار نوفمبر');
    const sel = screen.getByLabelText('تصفية التصنيف');
    expect(sel.querySelector('option[value="purchase"]')).not.toBeNull();
    expect(sel.querySelector('option[value="backup"]')).not.toBeNull();
  });
});
