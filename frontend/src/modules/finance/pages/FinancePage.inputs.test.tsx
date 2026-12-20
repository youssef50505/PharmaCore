import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage, isWholePiasters, sumPiasters } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };

function setup() {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/expenses') && init?.method === 'POST') return Promise.resolve(json(200, { id: 2, amount: 450.5 }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, branches: [], expenses: [] }));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return calls;
}
const summaryCalls = (calls: { url: string }[]) => calls.filter((c) => c.url.includes('/api/finance/summary'));

describe('FinancePage inputs', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('records an amount typed with Arabic-Indic digits and the Arabic decimal mark', async () => {
    const calls = setup();
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '٤٥٠٫٥' } });
    fireEvent.submit(desc.closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.init?.method === 'POST')!;
    expect(JSON.parse(post.init.body).amount).toBe(450.5);
  });

  it('sends a lone From date to the summary instead of ignoring it', async () => {
    const calls = setup();
    await screen.findByLabelText('من تاريخ');
    fireEvent.change(screen.getByLabelText('من تاريخ'), { target: { value: '2026-11-01' } });
    await waitFor(() => expect(summaryCalls(calls).some((c) => c.url.includes('date_from=2026-11-01'))).toBe(true));
  });

  it('refuses a From date after the To date with a clear message and no request', async () => {
    const calls = setup();
    await screen.findByLabelText('من تاريخ');
    fireEvent.change(screen.getByLabelText('من تاريخ'), { target: { value: '2026-12-02' } });
    fireEvent.change(screen.getByLabelText('إلى تاريخ'), { target: { value: '2026-12-01' } });
    expect(await screen.findByText('تاريخ البداية بعد تاريخ النهاية. صحّح التواريخ.')).toBeInTheDocument();
    expect(summaryCalls(calls).some((c) => c.url.includes('date_from=2026-12-02') && c.url.includes('date_to=2026-12-01'))).toBe(false);
  });
  it('refuses an amount with more decimals than a piastre has, and sends nothing', async () => {
    const calls = setup();
    const desc = await screen.findByLabelText('الوصف');
    fireEvent.change(desc, { target: { value: 'كهرباء' } });
    fireEvent.change(screen.getByLabelText('المبلغ'), { target: { value: '١٢٫٣٤٥' } });
    fireEvent.submit(desc.closest('form')!);
    expect(await screen.findByText('اكتب المبلغ بالقروش الصحاح: خانتين عشريتين على الأكبر.')).toBeInTheDocument();
    expect(calls.some((c) => c.init?.method === 'POST')).toBe(false);
  });

  it('adds the shown total in whole piasters, so 0.1 + 0.2 is exactly 0.3', () => {
    expect(sumPiasters([{ amount: '0.1' }, { amount: '0.2' }])).toBe(0.3);
    expect(0.1 + 0.2).not.toBe(0.3); // the float sum this replaced: 0.30000000000000004
  });

  it('treats 12.34 as whole piasters and 12.345 as not', () => {
    expect(isWholePiasters(12.34)).toBe(true);
    expect(isWholePiasters(0.01)).toBe(true);
    expect(isWholePiasters(12.345)).toBe(false);
    expect(isWholePiasters(10.005)).toBe(false);
  });
});
