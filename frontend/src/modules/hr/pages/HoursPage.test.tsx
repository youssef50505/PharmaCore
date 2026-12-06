import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { HoursPage } from '@/modules/hr/pages/HoursPage';
import { json } from '@/test/helpers';


function setup(checkedIn: boolean) {
  const user = {
    id: 9, username: 'delivery', full_name_en: 'Del', full_name_ar: 'د', role: 'delivery', branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['hours'] },
  };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/attendance/me')) {
      return Promise.resolve(json(200, { checked_in_now: checkedIn, days_worked: 3, total_hours: 12.5, records: [] }));
    }
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><HoursPage /></AppProvider>);
}

describe('HoursPage check-in toggle', () => {
  beforeEach(() => localStorage.clear());

  it('offers check-in when the employee is out', async () => {
    setup(false);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Check in' })).toBeInTheDocument());
  });

  it('offers check-out when the employee is in, with a named month picker', async () => {
    setup(true);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Check out' })).toBeInTheDocument());
    expect(screen.getByLabelText('Month')).toBeInTheDocument();
  });
});

describe('HoursPage payroll advance columns', () => {
  beforeEach(() => localStorage.clear());

  const render_ = (employees: any[], role: string) => {
    const user = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['hours'], view_staff: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/attendance/review')) return Promise.resolve(json(200, []));
      if (url.includes('/api/attendance/report')) return Promise.resolve(json(200, { month: '2026-03', grace_minutes: 10, employees }));
      if (url.includes('/api/attendance/me')) return Promise.resolve(json(200, { checked_in_now: false, days_worked: 0, total_hours: 0, records: [] }));
      return Promise.resolve(json(200, { mode: false, on_now: [], count: 0, rows: [], days: [], sessions: [] }));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><HoursPage /></AppProvider>);
  };
  const base = { user_id: 5, name_en: 'Mona', name_ar: 'منى', role: 'cashier', schedule: 'Morning (09:00 - 17:00)', schedule_known: true, weekly_off: 'Friday', days_worked: 20, hours: 160, late_count: 0, late_minutes: 0, late_days: [], early_leave_count: 0, early_leave_minutes: 0, early_days: [], absent_count: 0, absent_days: [], overtime_count: 0, overtime_minutes: 0, overtime_days: [], unclosed_days: [], leave_count: 0, leave_days: [], permission_count: 0, permission_hours: 0, permission_days: [] };

  it('shows the advance deduction and net pay for the owner', async () => {
    render_([{ ...base, total_pay: 5000, advance_deduction: 300, advance_outstanding: 600, pay_after_advances: 4700 }], 'admin');
    expect(await screen.findByText('Advance')).toBeInTheDocument();
    expect(screen.getByText('Net after advances')).toBeInTheDocument();
    expect(screen.getByText('-300')).toBeInTheDocument();
    expect(screen.getByText('4,700')).toBeInTheDocument();
  });

  it('shows what the absence cost, under the absent day count', async () => {
    render_([{ ...base, absent_count: 2, absent_days: ['2026-03-05', '2026-03-12'], absence_hours: 16, absence_pay: 320, total_pay: 5000 }], 'admin');
    await waitFor(() => expect(screen.getByText('Absent')).toBeInTheDocument());
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.getByText('320')).toBeInTheDocument();
  });

  it('shows the absence deduction with the days it was charged on and the day rate it used', async () => {
    render_([{ ...base, absent_count: 2, absent_days: ['2026-03-04', '2026-03-10'], absence_source: 'rota',
               absence_days_in_month: 31, absence_rostered_days: 22, absence_day_rate: 189.09,
               absence_absent_days: 2, absence_deduction: 378.18, total_pay: 5000 }], 'admin');
    await waitFor(() => expect(screen.getByText('Absent')).toBeInTheDocument());
    const money = screen.getByTestId('absence-deduction-5');
    expect(money.textContent).toContain('378.18');
    // the derivation travels with the figure, so the arithmetic can be checked without asking anyone
    const deriv = screen.getByTestId('absence-derivation-5');
    expect(deriv.textContent).toContain('Rostered days: 22 (the rota)');
    expect(deriv.textContent).toContain('Day rate: 189.09');
    expect(deriv.textContent).toContain('Days absent: 2');
    expect(deriv.textContent).toContain('Deduction: 378.18');
    expect(money.getAttribute('title')).toContain('Rostered days: 22 (the rota)');
    expect(screen.getByTestId('absence-source-5').textContent).toBe('rota');
  });

  it('says the days came from the weekly pattern when the employee has no rota', async () => {
    render_([{ ...base, absent_count: 1, absent_days: ['2026-03-12'], absence_source: 'weekly_pattern',
               absence_days_in_month: 31, absence_rostered_days: 27, absence_day_rate: 185.19,
               absence_absent_days: 1, absence_deduction: 185.19, total_pay: 5000 }], 'admin');
    await waitFor(() => expect(screen.getByText('Absent')).toBeInTheDocument());
    expect(screen.getByTestId('absence-source-5').textContent).toBe('weekly');
    expect(screen.getByTestId('absence-derivation-5').textContent).toContain('(the weekly pattern)');
  });

  it('shows the fixed allowance as its own line under the pay', async () => {
    render_([{ ...base, total_pay: 6200, allowance_amount: 1200 }], 'admin');
    await waitFor(() => expect(screen.getByText('Absent')).toBeInTheDocument());
    expect(screen.getByText('Allowance: 1,200')).toBeInTheDocument();
  });

  it('shows a manager the absent days but no pay, absence cost or allowance', async () => {
    render_([{ ...base, absent_count: 2, absent_days: ['2026-03-05', '2026-03-12'] }], 'shift_manager');
    await waitFor(() => expect(screen.getByText('Absent')).toBeInTheDocument());
    expect(screen.getByText('2')).toBeInTheDocument();
    expect(screen.queryByText('Pay')).toBeNull();
    expect(screen.queryByText(/Allowance/)).toBeNull();
    expect(screen.queryByText('320')).toBeNull();
  });

  it('shows no advance columns when the report carries none (shift manager)', async () => {
    render_([{ ...base }], 'shift_manager');
    await waitFor(() => expect(screen.getByText('Absent')).toBeInTheDocument());
    expect(screen.queryByText('Advance')).toBeNull();
    expect(screen.queryByText('Net after advances')).toBeNull();
  });
});

describe('HoursPage locked payroll month', () => {
  beforeEach(() => localStorage.clear());

  it('shows the locked notice and switches to live numbers', async () => {
    const user = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['hours'], view_staff: true } };
    const fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/attendance/review')) return Promise.resolve(json(200, []));
      if (url.includes('/api/attendance/report')) return Promise.resolve(json(200, { month: '2026-03', grace_minutes: 10, locked: true, employees: [] }));
      if (url.includes('/api/attendance/me')) return Promise.resolve(json(200, { checked_in_now: false, days_worked: 0, total_hours: 0, records: [] }));
      return Promise.resolve(json(200, { mode: false, on_now: [], count: 0, rows: [], days: [], sessions: [] }));
    });
    vi.stubGlobal('fetch', fetchMock);
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><HoursPage /></AppProvider>);
    await waitFor(() => expect(screen.getByText(/frozen at lock time/)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Show live numbers' }));
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).includes('live=true'))).toBe(true));
    expect(screen.getByRole('button', { name: 'Show frozen numbers' })).toBeInTheDocument();
  });
});

describe('HoursPage Arabic rendering', () => {
  beforeEach(() => localStorage.clear());

  it('shows my days count and record date in Arabic-Indic digits, not Latin/ISO', async () => {
    const user = { id: 9, username: 'pharma', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['hours'] } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/attendance/me')) return Promise.resolve(json(200, {
        month: '2026-03', checked_in_now: false, days_worked: 3, total_hours: 12.5,
        records: [{ id: 1, work_date: '2026-03-04', check_in: null, check_out: null, hours: 4, open: false, shift_name: 'Morning' }],
      }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><HoursPage /></AppProvider>);
    await waitFor(() => expect(screen.getByText('٣')).toBeInTheDocument());
    // ar-EG formats dates with Arabic-Indic digits and bidi marks around the slashes
    expect(screen.getByText((t) => t.replace(/\u200f/g, '') === '٠٤/٠٣/٢٠٢٦')).toBeInTheDocument();
    expect(screen.queryByText('2026-03-04')).toBeNull();
  });
});

describe('HoursPage bonus input', () => {
  beforeEach(() => localStorage.clear());

  const emp = { user_id: 5, name_en: 'Mona', name_ar: 'منى', role: 'cashier', schedule: 'Morning (09:00 - 17:00)', schedule_known: true, weekly_off: 'Friday', days_worked: 20, hours: 160, late_count: 0, late_minutes: 0, late_days: [], early_leave_count: 0, early_leave_minutes: 0, early_days: [], absent_count: 0, absent_days: [], overtime_count: 0, overtime_minutes: 0, overtime_days: [], unclosed_days: [], leave_count: 0, leave_days: [], permission_count: 0, permission_hours: 0, permission_days: [], total_pay: 5000, bonus_amount: 100 };

  const renderBonus = (lang: string, puts: any[]) => {
    const user = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['hours'], view_staff: true } };
    vi.stubGlobal('fetch', vi.fn((url: string, opts?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/attendance/review')) return Promise.resolve(json(200, []));
      if (url.includes('/api/attendance/report')) return Promise.resolve(json(200, { month: '2026-03', grace_minutes: 10, employees: [emp] }));
      if (url.includes('/api/attendance/me')) return Promise.resolve(json(200, { checked_in_now: false, days_worked: 0, total_hours: 0, records: [] }));
      if (url.includes('/api/payroll/bonus') && opts?.method === 'PUT') { puts.push(JSON.parse(opts.body)); return Promise.resolve(json(200, {})); }
      return Promise.resolve(json(200, { mode: false, on_now: [], count: 0, rows: [], days: [], sessions: [] }));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', lang);
    render(<AppProvider><HoursPage /></AppProvider>);
  };

  it('accepts a bonus typed in Arabic-Indic digits', async () => {
    const puts: any[] = [];
    renderBonus('ar', puts);
    const input = await screen.findByLabelText('بونص منى');
    const user = userEvent.setup();
    await user.clear(input);
    await user.type(input, '٥٠٠');
    fireEvent.blur(input);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0].amount).toBe(500);
    expect(puts[0].user_id).toBe(5);
  });

  it('rejects a non-numeric bonus and keeps the saved value', async () => {
    const puts: any[] = [];
    renderBonus('ar', puts);
    const input = await screen.findByLabelText('بونص منى') as HTMLInputElement;
    const user = userEvent.setup();
    await user.clear(input);
    await user.type(input, 'abc');
    fireEvent.blur(input);
    expect(await screen.findByText('اكتب مبلغ البونص بالأرقام.')).toBeInTheDocument();
    expect(puts).toHaveLength(0);
    expect(input.value).toBe('100');
  });
});
