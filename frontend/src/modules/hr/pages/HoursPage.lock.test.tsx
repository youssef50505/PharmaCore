import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { HoursPage } from '@/modules/hr/pages/HoursPage';
import { json } from '@/test/helpers';

// The payroll run screen sends the owner here to lock the month before paying; without a
// lock/unlock control on this page the whole payroll flow dead-ends in the UI.
function setupPage(role: string, locked: boolean) {
  const user = {
    id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
    permissions: { pages: ['hours'], view_staff: true },
  };
  const calls: { url: string; opts?: any }[] = [];
  const fetchMock = vi.fn((url: string, opts?: any) => {
    calls.push({ url: String(url), opts });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/attendance/review')) return Promise.resolve(json(200, []));
    if (url.includes('/api/attendance/report')) return Promise.resolve(json(200, { month: '2026-03', grace_minutes: 10, locked, employees: [] }));
    if (url.includes('/api/attendance/me')) return Promise.resolve(json(200, { checked_in_now: false, days_worked: 0, total_hours: 0, records: [] }));
    if (url.includes('/api/payroll/lock') || url.includes('/api/payroll/unlock')) return Promise.resolve(json(200, { status: 'ok', month: '2026-03' }));
    return Promise.resolve(json(200, { mode: false, on_now: [], count: 0, rows: [], days: [], sessions: [] }));
  });
  vi.stubGlobal('fetch', fetchMock);
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><HoursPage /></AppProvider>);
  return calls;
}

async function pickMarch() {
  await waitFor(() => expect(screen.getByText(/Attendance report/)).toBeInTheDocument());
  fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2026-03' } });
  await waitFor(() => expect(screen.getByText(/Attendance report/)).toBeInTheDocument());
}

describe('HoursPage payroll month lock control', () => {
  beforeEach(() => localStorage.clear());

  it('lets the owner lock an unlocked month from the attendance report', async () => {
    const calls = setupPage('admin', false);
    await pickMarch();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.click(await screen.findByRole('button', { name: /lock payroll month/i }));
    await waitFor(() => {
      const lock = calls.find((c) => c.url.includes('/api/payroll/lock') && !c.url.includes('locks'));
      expect(lock).toBeTruthy();
      expect(lock!.opts?.method).toBe('POST');
      expect(JSON.parse(lock!.opts?.body).month).toBe('2026-03');
    });
  });

  it('lets the owner unlock a locked month only after typing the reason', async () => {
    const calls = setupPage('admin', true);
    await pickMarch();
    const promptSpy = vi.spyOn(window, 'prompt').mockReturnValue('new hire missed');
    fireEvent.click(await screen.findByRole('button', { name: /unlock/i }));
    await waitFor(() => {
      const unlock = calls.find((c) => c.url.includes('/api/payroll/unlock'));
      expect(unlock).toBeTruthy();
      expect(unlock!.opts?.method).toBe('POST');
      const body = JSON.parse(unlock!.opts?.body);
      expect(body.month).toBe('2026-03');
      expect(body.note).toBe('new hire missed');
    });
    expect(promptSpy).toHaveBeenCalled();
  });

  it('hides the lock control from a shift manager who can only view staff', async () => {
    setupPage('shift_manager', false);
    await pickMarch();
    expect(screen.queryByRole('button', { name: /lock payroll month/i })).toBeNull();
  });
});
