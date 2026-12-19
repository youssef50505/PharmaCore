import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { json } from '@/test/helpers';

// Arabic UI (RTL): money and percents render with Arabic-Indic digits inside an LTR isolate,
// branch names fall back to Arabic, search folds Arabic spelling, and the chart stays LTR.

const LRI = '⁦';
const PDI = '⁩';

const adminUser = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };
const staffUser = { ...adminUser, id: 2, username: 'ph', role: 'pharmacist' };

const EXPENSES = [
  { id: 1, expense_date: '2026-11-27', branch_id: 1, branch_name_en: 'Main', category: 'rent', description: 'إيجار المخزن 450', payment_method: 'cash', amount: 0.1 },
  { id: 2, expense_date: '2026-11-27', branch_id: 2, branch_name_en: 'Maadi', category: 'utilities', description: 'كهرباء', payment_method: 'instapay', amount: 0.2 },
];

function summary(expenses: any[], pnl: any = {}) {
  return {
    pnl: { revenue: 5000, cogs: 2500, gross_profit: 2500, gross_margin_pct: 50, net_profit: -1234.5, ...pnl },
    payment_methods: [{ method: 'cash', amount: 5000 }],
    expense_categories: [],
    branches: [{ branch_id: 2, name_en: 'Maadi', name_ar: 'المعادي', revenue: 5000, gross_profit: 2500, expenses: 100, net_profit: 2400 }],
    expenses, expenses_count: expenses.length,
  };
}

function setup(opts?: { user?: any; pnl?: any; expenses?: any[] }) {
  const user = opts?.user ?? adminUser;
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/finance/summary')) return Promise.resolve(json(200, summary(opts?.expenses ?? EXPENSES, opts?.pnl)));
    if (url.includes('/api/branches')) {
      return Promise.resolve(json(200, [
        { id: 1, name_en: 'Main', name_ar: 'الرئيسي', code: 'B1' },
        { id: 2, name_en: 'Maadi', name_ar: 'المعادي', code: 'B2' },
      ]));
    }
    return Promise.resolve(json(200, []));
  }));
  return render(<AppProvider><FinancePage /></AppProvider>);
}

/** Finds an element whose textContent carries the fragment (money strings span several text nodes). */
// formatEGP keeps the amount and the currency on one line with a word joiner (U+2060) inside ج.م,
// so the fragment match ignores the invisible marks the formatter adds.
const plain = (s: string) => s.replace(/[\u2060\u00A0]/g, (m) => (m === '\u00A0' ? ' ' : ''));

async function findInText(fragment: string) {
  await waitFor(() => {
    const hit = Array.from(document.querySelectorAll('div,span,b,td')).some((el) => plain(el.textContent || '').includes(plain(fragment)));
    expect(hit, `expected some element to contain ${JSON.stringify(fragment)}`).toBe(true);
  });
}

describe('FinancePage Arabic (RTL) rendering', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows a negative net profit in Arabic-Indic digits with the minus in front, inside an LTR isolate', async () => {
    setup();
    // formatEGP: LRI + '-' + ١٬٢٣٤٫٥٠ + LRM + NBSP + ج.م + PDI - the sign must lead the digits even inside RTL text
    await findInText(`${LRI}-١٬٢٣٤٫٥٠`);
    await findInText('ج.م');
  });

  it('shows the margin percent in Arabic-Indic digits with the Arabic percent sign, isolated', async () => {
    setup();
    await findInText(`${LRI}٥٠٪${PDI}`);
  });

  it('names branches in Arabic in the profit-by-branch table and the expense rows', async () => {
    setup();
    expect((await screen.findAllByText('المعادي')).length).toBeGreaterThan(0);
    // the expense on branch 2 renders the Arabic name, never the English fallback
    const cell = (await screen.findAllByText('المعادي'))[0].closest('tr');
    expect(cell?.textContent).not.toContain('Maadi');
  });

  it('formats the shown total: 0.1 + 0.2 renders ٠٫٣٠, never the raw float tail', async () => {
    setup();
    await screen.findByText('إيجار المخزن 450');
    await findInText(`${LRI}٠٫٣٠`);
    expect(document.body.textContent).not.toContain('0.30000000000000004');
  });

  it('folds Arabic spelling and digit styles when searching the expenses ledger', async () => {
    setup();
    await screen.findByText('إيجار المخزن 450');
    // bare alef finds أ/إ, and Arabic-Indic digits find Western digits
    await userEvent.type(screen.getByLabelText('بحث في الوصف'), 'ايجار ٤٥٠');
    expect(await screen.findByText('إيجار المخزن 450')).toBeInTheDocument();
    expect(screen.queryByText('كهرباء')).not.toBeInTheDocument();
    // and the shown total follows the filter down to the one matching row
    await findInText(`${LRI}٠٫١٠`);
  });

  it('keeps the payment-method chart left-to-right inside the RTL page', async () => {
    const { container } = setup();
    await screen.findByText('إيجار المخزن 450');
    const chart = container.querySelector('div[dir="ltr"]');
    expect(chart).not.toBeNull();
  });

  it('offers the e-invoice tab to the owner only', async () => {
    const { unmount } = setup();
    expect(await screen.findByRole('tab', { name: 'الفاتورة الإلكترونية' })).toBeInTheDocument();
    unmount();
    setup({ user: staffUser });
    await screen.findByText('إيجار المخزن 450');
    expect(screen.queryByRole('tab', { name: 'الفاتورة الإلكترونية' })).not.toBeInTheDocument();
  });

  it('filters the ledger by category in Arabic labels', async () => {
    setup();
    await screen.findByText('إيجار المخزن 450');
    fireEvent.change(screen.getByLabelText('تصفية التصنيف'), { target: { value: 'utilities' } });
    expect(await screen.findByText('كهرباء')).toBeInTheDocument();
    expect(screen.queryByText('إيجار المخزن 450')).not.toBeInTheDocument();
  });
});
