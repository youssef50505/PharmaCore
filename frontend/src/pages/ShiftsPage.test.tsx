import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { ShiftsPage } from './ShiftsPage';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

function setup(role: string, permissions: Record<string, unknown>) {
  const user = {
    id: 7, username: role, full_name_en: 'T', full_name_ar: 'ت', role, branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['shifts'], ...permissions },
  };
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'forbidden' }));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: !!permissions.close_shift }));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
  return fn;
}

const calls = (fn: ReturnType<typeof vi.fn>, part: string) => fn.mock.calls.filter((c) => String(c[0]).includes(part)).length;

describe('ShiftsPage staff list', () => {
  it('does not ask a cashier for /api/users (it would be 403)', async () => {
    const fn = setup('cashier', { view_staff: false, close_shift: false });
    await waitFor(() => expect(calls(fn, '/api/shifts/current')).toBeGreaterThan(0));
    expect(calls(fn, '/api/users')).toBe(0);
  });

  it('asks the shift manager for the staff list', async () => {
    const fn = setup('shift_manager', { view_staff: true, close_shift: true });
    await waitFor(() => expect(calls(fn, '/api/users')).toBeGreaterThan(0));
    expect(screen.getByText(/Shift|الشفت/)).toBeInTheDocument();
  });
});
