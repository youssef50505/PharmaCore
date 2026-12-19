import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { DailyClosing } from '@/modules/shifts/components/DailyClosing';

const user = (role: string) => ({ id: 1, username: role, full_name_en: 'U', full_name_ar: 'م', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const CLOSING = {
  day: '2026-11-27', branch_id: null,
  sales: { invoices: 4, gross: 200.1, by_method: [{ method: 'cash', amount: 150.1 }, { method: 'card', amount: 50 }] },
  returns: { count: 1, total: 20, cash: 20 },
  expenses: { count: 2, total: 15, cash: 10, supplier_payments_total: 0, supplier_payments_cash: 0 },
  net_sales: 180.1,
  shifts: [{ id: 7, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', status: 'closed', opened_at: '2026-11-27T09:00:00', closed_at: '2026-11-27T17:00:00',
    opened_by: { en: 'Owner', ar: 'المدير' }, closed_by: { en: 'Owner', ar: 'المدير' }, opening_cash: 200, expected_cash: 290.1, counted_cash: 285.1, difference: -5, reason: 'عملة صغيرة' }],
  reconciliation: { closed_shifts: 1, open_shifts: 0, expected_cash: 290.1, counted_cash: 285.1, variance: -5, net_cash_recorded: 90.1, cash_sales_outside_shifts: 30, cash_expenses_outside_shifts: 0, balanced: false },
};
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'content-type': 'application/json' } });

function setup(role: string, closing: any = CLOSING) {
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    urls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(user(role)));
    if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(closing));
    return Promise.resolve(json([]));
  }));
  render(<AppProvider><DailyClosing /></AppProvider>);
  return urls;
}

describe('DailyClosing', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows the shift variance, its reason and the outside-shift cash warning to the owner', async () => {
    setup('admin');
    expect(await screen.findByText('الإغلاق اليومي', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByText('عملة صغيرة')).toBeInTheDocument();
    expect(screen.getByText('المطابقة محتاجة مراجعة')).toBeInTheDocument();
    expect(screen.getByText(/مبيعات كاش خارج أي شيفت/)).toBeInTheDocument();
  });

  it('shows company cash paid into a drawer as part of the day\'s cash', async () => {
    setup('admin', { ...CLOSING, reconciliation: { ...CLOSING.reconciliation, net_cash_recorded: 158.1, claim_settlements_cash: 68 } });
    expect(await screen.findByText(/كاش شركات دخل الدرج/)).toBeInTheDocument();
  });

  it('names the cash still with the delivery drivers', async () => {
    setup('admin', { ...CLOSING, reconciliation: { ...CLOSING.reconciliation, cash_with_drivers: 45 } });
    expect(await screen.findByText(/كاش لسه مع المناديب/)).toBeInTheDocument();
  });

  it('shows the corrections that explain the drawer and what is still unexplained', async () => {
    setup('admin', { ...CLOSING, reconciliation: { ...CLOSING.reconciliation, balanced: true,
      corrections: { count: 1, net_adjustment: -5, shifts: [{ shift_id: 7, count: 1, net_adjustment: -5 }] }, unexplained_variance: 0 } });
    expect(await screen.findByText('الدرج مطابق للمسجّل')).toBeInTheDocument();
    const line = screen.getByText(/تصحيحات مسجلة على الشيفتات/);
    expect(line).toHaveTextContent('لسه مش مفسر');
  });

  it('opens on the shop\'s own day, not on the device clock', async () => {
    // a till whose clock is a day off used to open the closing on the wrong day and show an empty sheet
    const urls = setup('admin');
    expect(await screen.findByText('الإغلاق اليومي', { selector: 'h3' })).toBeInTheDocument();
    const closing = urls.find((u) => u.includes('/api/finance/daily-closing'));
    expect(closing).toBeTruthy();
    expect(closing!).not.toMatch(/[?&]day=/);  // the server decides today, the browser does not
    // The field speaks the product's one date format now, not the browser's: ٢٧/١١/٢٠٢٦, and the day sent is still ISO.
    expect((screen.getByLabelText('اليوم') as HTMLInputElement).value).toBe('٢٧/١١/٢٠٢٦');
  });

  it('asks for the day the owner picks', async () => {
    const urls = setup('admin');
    const input = await screen.findByLabelText('اليوم');
    fireEvent.change(input, { target: { value: '2026-11-26' } });
    await waitFor(() => expect(urls.some((u) => u.includes('day=2026-11-26'))).toBe(true));
  });

  it('renders nothing and never calls the endpoint for a non-owner', async () => {
    const urls = setup('pharmacist');
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText('الإغلاق اليومي', { selector: 'h3' })).toBeNull();
    expect(urls.some((u) => u.includes('daily-closing'))).toBe(false);
  });
});
