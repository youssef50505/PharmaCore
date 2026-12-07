import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { PayrollRunPage } from '@/modules/hr/pages/PayrollRunPage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['payroll'] } };
const RUN = { month: '2026-10', total_net: 3000, total_paid: 1000, unpaid_count: 1, unpaid_total: 2000,
  employees: [
    { user_id: 2, name_en: 'Sara', name_ar: 'سارة', net_pay: 1000, paid: true, paid_amount: 1000, paid_at: '2026-11-01T10:00:00' },
    { user_id: 3, name_en: 'Omar', name_ar: 'عمر', net_pay: 2000, paid: false, paid_amount: null, paid_at: null },
  ] };

function setup(getRes: () => Response, post?: () => Response) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/payroll/run')) return Promise.resolve(init?.method === 'POST' && post ? post() : getRes());
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><PayrollRunPage /></AppProvider>);
  return calls;
}

describe('PayrollRunPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('lists employees with paid status and totals', async () => {
    setup(() => json(200, RUN));
    expect(await screen.findByText('Omar')).toBeInTheDocument();
    expect(screen.getByText('Paid')).toBeInTheDocument();
    expect(screen.getByText('Unpaid')).toBeInTheDocument();
  });

  it('names employees with nothing to pay so the month is not read as finished', async () => {
    setup(() => json(200, { ...RUN, no_pay_count: 1, no_pay_advance_count: 1,
      no_pay_employees: [{ user_id: 4, name_en: 'Hany', name_ar: 'هاني', net_pay: 0, reason: 'advance' }] }));
    const note = await screen.findByRole('note');
    expect(note).toHaveTextContent(/nothing to pay this month/);
    expect(note).toHaveTextContent(/advance installments cover their pay/);
    expect(note).toHaveTextContent('Hany');
  });

  it('does not blame advances for a row that is zero on its own', async () => {
    // a zero that no advance caused used to be explained with advances anyway, which sent the owner looking for a
    // deduction that did not exist; the two causes are separate notes now
    setup(() => json(200, { ...RUN, no_pay_count: 1, no_pay_nothing_due_count: 1,
      no_pay_employees: [{ user_id: 5, name_en: 'Sami', name_ar: 'سامي', net_pay: 0, reason: 'nothing_due' }] }));
    const note = await screen.findByRole('note');
    expect(note).toHaveTextContent(/no advance is the reason/);
    expect(note).toHaveTextContent('Sami');
    expect(screen.queryByText(/advance installments cover their pay/)).toBeNull();
  });

  it('explains a month that is not locked yet', async () => {
    setup(() => json(409, { detail: { code: 'payroll_month_not_locked', message: 'x' } }));
    expect(await screen.findByText(/not locked yet/)).toBeInTheDocument();
  });

  it('reads an open month live and lets the owner pay before it is locked', async () => {
    // an open month used to come back 409, so nothing could be paid until the month was locked; the owner asked to pay
    // the current month as it runs, so the screen reads live figures and the pay button works while it is still open
    setup(() => json(200, { ...RUN, locked: false, unpaid_after_lock: 0 }));
    expect(await screen.findByTestId('payroll-open-month')).toHaveTextContent(/still open/);
    expect(screen.getByRole('button', { name: 'Pay unpaid employees' })).toBeEnabled();
    expect(screen.queryByTestId('unpaid-after-lock')).toBeNull();
  });

  it('names what stayed unpaid on a locked month beside what was paid', async () => {
    // on a locked month the leftover is not "still to pay" on a moving sheet: it is a named due that stays on that month
    setup(() => json(200, { ...RUN, locked: true, unpaid_after_lock: 2000 }));
    const line = await screen.findByTestId('unpaid-after-lock');
    expect(line).toHaveTextContent(/Unpaid, still due on this month/);
    expect(line).toHaveTextContent(/EGP 2,000\.00/);
    expect(screen.getByText(/Paid: EGP 1,000\.00/)).toBeInTheDocument();
    expect(screen.queryByText(/Still to pay/)).toBeNull();
    expect(screen.queryByTestId('payroll-open-month')).toBeNull();
  });

  it('does not pay when the owner cancels the confirmation', async () => {
    const calls = setup(() => json(200, RUN));
    await screen.findByText('Omar');
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'Pay unpaid employees' }));
    expect(calls.some((c) => c.init?.method === 'POST')).toBe(false);
  });

  it('pays once after confirmation with the chosen method', async () => {
    const calls = setup(() => json(200, RUN), () => json(200, { ...RUN, paid_now: 1, total_paid_now: 2000, unpaid_count: 0, unpaid_total: 0, total_paid: 3000 }));
    await screen.findByText('Omar');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await userEvent.selectOptions(screen.getByLabelText('Pay by'), 'cash');
    await userEvent.click(screen.getByRole('button', { name: 'Pay unpaid employees' }));
    const posts = calls.filter((c) => c.init?.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(JSON.parse(posts[0].init.body)).toEqual({ month: expect.stringMatching(/^\d{4}-\d{2}$/), payment_method: 'cash' });
    expect(screen.getByRole('button', { name: 'Pay unpaid employees' })).toBeDisabled();
  });

  it('shows an empty state with no employees', async () => {
    setup(() => json(200, { ...RUN, employees: [], total_net: 0, total_paid: 0, unpaid_count: 0, unpaid_total: 0 }));
    expect(await screen.findByText(/No employees/)).toBeInTheDocument();
  });

  it('offers the month payslips once the run is loaded', async () => {
    setup(() => json(200, RUN));
    expect(await screen.findByRole('button', { name: /Payslips \(PDF\)/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Payroll \(Excel\)/ })).toBeInTheDocument();
  });

  it('prints just one employee\'s payslip from their row', async () => {
    (URL as any).createObjectURL = vi.fn(() => 'blob:x');
    (URL as any).revokeObjectURL = vi.fn();
    const calls = setup(() => json(200, RUN));
    await screen.findByText('Omar');
    const buttons = screen.getAllByRole('button', { name: 'Payslip (PDF)' });
    expect(buttons).toHaveLength(2);
    await userEvent.click(buttons[1]); // Omar, user_id 3
    expect(calls.some((c) => c.url.includes('/api/payroll/payslips?month=') && c.url.includes('user_id=3') && c.url.includes('fmt=pdf'))).toBe(true);
  });
});
