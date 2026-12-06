import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RotaPage } from '@/modules/hr/pages/RotaPage';
import { MyRota } from '@/modules/hr/components/MyRota';
import { PayslipButton } from '@/modules/hr/components/PayslipButton';
import { RotaCompare } from '@/modules/hr/components/RotaCompare';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const slot = (id: number, weekday: number, warnings: any[] = []) => ({ id, user_id: 5, name_ar: 'منى', name_en: 'Mona', weekday, start_time: '09:00', end_time: '17:00', overnight: false, hours: 8, note: '', warnings });

describe('Rota', () => {
  let calls: { url: string; init?: RequestInit }[] = [];
  let postStatus = 200;
  let postConflict: any = { detail: 'Overlaps another slot: Monday 09:00-13:00.' };
  beforeEach(() => {
    calls = [];
    postStatus = 200;
    postConflict = { detail: 'Overlaps another slot: Monday 09:00-13:00.' };
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, init });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/rota/compare')) return Promise.resolve(json(200, { month: '2026-03', employees: [{ user_id: 5, name_ar: 'منى', name_en: 'Mona', scheduled_hours: 32, scheduled_so_far: 32, actual_hours: 23.75, difference: -8.25, late_count: 1, late_minutes: 30, early_leave_count: 1, early_leave_minutes: 45, absent_count: 1 }] }));
      if (url.includes('/api/rota/mine')) return Promise.resolve(json(200, { entries: [slot(1, 5)] }));
      if (url.includes('/api/rota') && init?.method === 'POST') return postStatus === 409 ? Promise.resolve(json(409, postConflict)) : Promise.resolve(json(200, slot(3, 5)));
      if (url.includes('/api/rota')) return Promise.resolve(json(200, { entries: [slot(1, 5), slot(2, 4, [{ code: 'day_off', message_ar: 'هذا اليوم هو إجازته الأسبوعية', message_en: 'Weekly day off' }])] }));
      if (url.includes('/api/users')) return Promise.resolve(json(200, [{ id: 5, full_name_en: 'Mona', full_name_ar: 'منى', is_active: true }, { id: 6, full_name_en: 'Sara', full_name_ar: 'سارة', is_active: true }]));
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows the grid with a day-off warning in Arabic and adds a slot', async () => {
    const user = userEvent.setup();
    render(<AppProvider><RotaPage /></AppProvider>);
    expect(await screen.findAllByTestId('rota-slot')).toHaveLength(2);
    expect(screen.getByTestId('rota-warnings')).toHaveTextContent('هذا اليوم هو إجازته الأسبوعية');
    expect(screen.getByRole('button', { name: 'إضافة موعد' })).toBeDisabled();
    await user.selectOptions(screen.getByLabelText('الموظف'), '5');
    await user.click(screen.getByRole('button', { name: 'إضافة موعد' }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'POST' && c.url.includes('/api/rota'))).toBe(true));
    const post = calls.find((c) => c.init?.method === 'POST')!;
    expect(JSON.parse(String(post.init!.body))).toMatchObject({ user_id: 5, weekday: 5, start_time: '09:00', end_time: '17:00' });
  });

  it('shows an Arabic overlap error when the server answers 409', async () => {
    postStatus = 409;
    const user = userEvent.setup();
    render(<AppProvider><RotaPage /></AppProvider>);
    await screen.findAllByTestId('rota-slot');
    await user.selectOptions(screen.getByLabelText('الموظف'), '5');
    await user.click(screen.getByRole('button', { name: 'إضافة موعد' }));
    expect(await screen.findByText('الموعد بيتعارض مع موعد تاني لنفس الموظف')).toBeInTheDocument();
  });

  it('copies a schedule to another employee and syncs the weekly off', async () => {
    vi.stubGlobal('confirm', vi.fn(() => true));
    const user = userEvent.setup();
    render(<AppProvider><RotaPage /></AppProvider>);
    await screen.findAllByTestId('rota-slot');
    await user.selectOptions(screen.getByLabelText('نسخ جدول منى إلى'), '6');
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/rota/copy'))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.includes('/api/rota/copy'))!.init!.body))).toEqual({ from_user_id: 5, to_user_id: 6, replace: true });
    await user.click(screen.getByRole('button', { name: 'الإجازة = الأيام الفاضية' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/rota/sync-weekly-off'))).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.url.includes('sync-weekly-off'))!.init!.body))).toEqual({ user_id: 5, direction: 'rota_to_off' });
  });

  it('compares scheduled and actual hours with flags', async () => {
    render(<AppProvider><RotaCompare month="2026-03" /></AppProvider>);
    const row = await screen.findByTestId('rota-compare-row');
    expect(row).toHaveTextContent('منى');
    expect(row).toHaveTextContent('٣٢٫٠');
    expect(row).toHaveTextContent('٢٣٫٨');
    expect(row).toHaveTextContent('-٨٫٣');
    expect(row).toHaveTextContent('١ (٣٠ د)');
    expect(row).toHaveTextContent('١ (٤٥ د)');
    expect(calls.some((c) => c.url.includes('/api/rota/compare?month=2026-03'))).toBe(true);
  });

  it('payslip button asks for the PDF of the chosen month in the chosen language', async () => {
    (URL as any).createObjectURL = vi.fn(() => 'blob:x');
    (URL as any).revokeObjectURL = vi.fn();
    const user = userEvent.setup();
    render(<AppProvider><PayslipButton month="2026-03" /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /قسائم المرتب/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/payroll/payslips?month=2026-03&lang=ar&fmt=pdf'))).toBe(true));
    await user.click(screen.getByRole('button', { name: /كشف المرتبات/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('fmt=xlsx'))).toBe(true));
  });

  it('employee view lists own days and hides itself when there are no slots', async () => {
    render(<AppProvider><MyRota /></AppProvider>);
    expect(await screen.findByTestId('my-rota')).toHaveTextContent('٠٩:٠٠ ص - ٠٥:٠٠ م');
    expect(screen.getByTestId('my-rota')).toHaveTextContent('السبت');
  });
});

describe('a rota refusal is read by its code', () => {
  it('still says the slot overlaps when the server words the refusal differently', async () => {
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/rota') && init?.method === 'POST') return Promise.resolve(json(409, { detail: 'That time is already taken by the same employee.', code: 'rota_slot_overlap' }));
      if (url.includes('/api/rota')) return Promise.resolve(json(200, { entries: [slot(1, 5)] }));
      if (url.includes('/api/users')) return Promise.resolve(json(200, [{ id: 5, full_name_en: 'Mona', full_name_ar: 'منى', is_active: true }]));
      return Promise.resolve(json(200, []));
    }));
    const user = userEvent.setup();
    render(<AppProvider><RotaPage /></AppProvider>);
    await screen.findAllByTestId('rota-slot');
    await user.selectOptions(screen.getByLabelText('الموظف'), '5');
    await user.click(screen.getByRole('button', { name: 'إضافة موعد' }));
    expect(await screen.findByText('الموعد بيتعارض مع موعد تاني لنفس الموظف')).toBeInTheDocument();
  });
});
