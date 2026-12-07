import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 10, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c', permissions: { pages: ['finance'] } };
const EXPENSES = [
  { id: 1, expense_date: '2026-11-27', branch_id: 10, branch_name_en: 'Maadi', category: 'other', description: '=HYPERLINK("http://evil.example")', payment_method: 'cash', amount: 100 },
  { id: 2, expense_date: '2026-11-27', branch_id: 10, branch_name_en: 'Maadi', category: 'rent', description: 'Rent', payment_method: 'cash', amount: -50 },
];

function setup(pdfStatus = 200) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, { pnl: {}, payment_breakdown: {}, expense_breakdown: {}, branches: [], by_branch: [], daily: [], expenses: EXPENSES }));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 10, name_en: 'Maadi', name_ar: 'المعادي', code: 'B10' }]));
    if (url.includes('/api/reports/export')) return Promise.resolve(json(pdfStatus, { detail: 'Export refused' }));
    if (url.includes('/api/finance/expenses') && init?.method === 'POST') return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><FinancePage /></AppProvider>);
  return calls;
}

describe('FinancePage exports and expense branch', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('the CSV export neutralises formulas but keeps negative amounts as numbers', async () => {
    let blob: Blob | undefined;
    (URL as any).createObjectURL = vi.fn((b: Blob) => { blob = b; return 'blob:x'; });
    (URL as any).revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    setup();
    const user = userEvent.setup();
    await screen.findByText(/HYPERLINK/);
    await user.click(screen.getByRole('button', { name: 'CSV' }));
    const text: string = await new Promise((res) => { const r = new FileReader(); r.onload = () => res(String(r.result)); r.readAsText(blob!); });
    expect(text).toContain(`"'=HYPERLINK(""http://evil.example"")"`);
    expect(text).toContain('"-50"');
  });

  it('the financial PDF export keeps the UI language and tells the user when it fails', async () => {
    const calls = setup(500);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /Financial PDF/ }));
    expect(await screen.findByText(/Export refused/)).toBeInTheDocument();
    expect(calls.find((c) => c.url.includes('/api/reports/export'))!.url).toContain('lang=en');
    // same period as the summary on screen, so the PDF is not "everything ever recorded"
    expect(calls.find((c) => c.url.includes('/api/reports/export'))!.url).toMatch(/date_from=\d{4}-\d{2}-\d{2}&date_to=\d{4}-\d{2}-\d{2}/);
  });

  it('records a new expense against a branch that exists, even when the branch list loaded after the form', async () => {
    const calls = setup();
    const user = userEvent.setup();
    await screen.findByText(/HYPERLINK/);
    await user.type(screen.getByLabelText('Description'), 'Cleaning');
    await user.type(screen.getByLabelText('Amount'), '120');  // the amount box opens empty (#1868)
    await user.click(screen.getByRole('button', { name: /Save Expense/ }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'POST' && c.url.includes('/api/finance/expenses'))).toBe(true));
    const post = calls.find((c) => c.init?.method === 'POST' && c.url.includes('/api/finance/expenses'))!;
    expect(JSON.parse(post.init.body).branch_id).toBe(10);
  });
});
