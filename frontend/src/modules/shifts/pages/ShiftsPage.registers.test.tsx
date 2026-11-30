import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

const OWNER = {
  id: 7, username: 'owner', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
  permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true, view_staff: false },
};

const TWO_DRAWERS = [
  { id: 1, branch_id: 1, name: 'Main', is_active: true, open_shift_id: null },
  { id: 2, branch_id: 1, name: 'Counter 2', is_active: true, open_shift_id: null },
];

function setup(current: any, writes: { url: string; body: any }[] = []) {
  const fn = vi.fn((url: string, init?: any) => {
    if (init?.method && init.method !== 'GET') {
      writes.push({ url, body: init.body ? JSON.parse(init.body) : null });
      return Promise.resolve(json(200, { id: 9, name: 'Counter 3', is_active: true }));
    }
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, OWNER));
    if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, current));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
  return fn;
}

describe('ShiftsPage cash drawers', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('makes the opener choose a drawer when the branch has more than one', async () => {
    const writes: { url: string; body: any }[] = [];
    setup({ branch_id: 1, shift: null, can_open: true, registers: TWO_DRAWERS, open_shifts: [] }, writes);
    const drawer = await screen.findByLabelText('Drawer');
    expect(screen.getByRole('button', { name: /Open shift/i })).toBeDisabled();
    fireEvent.change(drawer, { target: { value: '2' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /Open shift/i })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: /Open shift/i }));
    await waitFor(() => expect(writes.filter((w) => w.url.includes('/api/shifts/open'))).toHaveLength(1));
    expect(writes.find((w) => w.url.includes('/api/shifts/open'))!.body).toMatchObject({ register_id: 2 });
  });

  it('leaves the drawer out of the request when the branch has one drawer', async () => {
    const writes: { url: string; body: any }[] = [];
    setup({ branch_id: 1, shift: null, can_open: true, registers: [TWO_DRAWERS[0]], open_shifts: [] }, writes);
    await screen.findByLabelText('Drawer');
    fireEvent.click(screen.getByRole('button', { name: /Open shift/i }));
    await waitFor(() => expect(writes.filter((w) => w.url.includes('/api/shifts/open'))).toHaveLength(1));
    expect(writes.find((w) => w.url.includes('/api/shifts/open'))!.body.register_id).toBeUndefined();
  });

  it('lists every open drawer when the branch runs several at once', async () => {
    setup({
      branch_id: 1, shift: null, can_open: true, registers: TWO_DRAWERS,
      open_shifts: [
        { id: 11, register_id: 1, register_name: 'Main', opened_by: { en: 'Sara', ar: 'سارة' }, opened_at: '2026-11-30T09:00:00' },
        { id: 12, register_id: 2, register_name: 'Counter 2', opened_by: { en: 'Ali', ar: 'علي' }, opened_at: '2026-11-30T09:05:00' },
      ],
    });
    const panel = await screen.findByTestId('open-drawers');
    expect(panel.textContent).toContain('Main');
    expect(panel.textContent).toContain('Counter 2');
    expect(panel.textContent).toContain('Sara');
  });

  it('lets the owner add a drawer from the shift screen', async () => {
    const writes: { url: string; body: any }[] = [];
    setup({ branch_id: 1, shift: null, can_open: true, registers: [TWO_DRAWERS[0]], open_shifts: [] }, writes);
    const input = await screen.findByLabelText('New drawer name');
    fireEvent.change(input, { target: { value: 'Counter 3' } });
    fireEvent.click(screen.getByRole('button', { name: /Add drawer/i }));
    await waitFor(() => expect(writes.filter((w) => w.url.includes('/api/registers'))).toHaveLength(1));
    expect(writes.find((w) => w.url.includes('/api/registers'))!.body).toMatchObject({ name: 'Counter 3', branch_id: 1 });
  });

  it('shows the drawer name on the open shift card', async () => {
    setup({
      branch_id: 1, can_open: true, registers: TWO_DRAWERS,
      shift: {
        id: 5, status: 'open', opened_at: '2026-11-30T09:00:00', opened_by: { en: 'Sara', ar: 'سارة' },
        branch_name_en: 'Main', branch_name_ar: 'الرئيسي', register_id: 2, register_name: 'Counter 2',
        can_close: true, members: [], figures: { sales_total: 0, invoices: 0, by_method: [] },
      },
      open_shifts: [],
    });
    const badge = await screen.findByTestId('shift-drawer');
    expect(badge.textContent).toContain('Counter 2');
  });
});
