import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

const user = {
  id: 7, username: 'cashier', full_name_en: 'T', full_name_ar: 'ت', role: 'assistant', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
  permissions: { pages: ['shifts'], close_shift: true, view_staff: false },
};

const lastClosed = { shift_id: 9, counted_cash: 120, closed_at: '2026-12-05T09:00:00', closed_by: { en: 'Omar Khaled', ar: 'عمر خالد' } };

function setup(openResponse: Record<string, unknown>) {
  const fn = vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'forbidden' }));
    if (url.includes('/api/shifts/open')) return Promise.resolve(json(200, openResponse));
    if (url.includes('/api/shifts/current')) {
      return Promise.resolve(json(200, {
        branch_id: 1, shift: null, can_open: true,
        registers: [{ id: 1, name: 'Main', is_active: true, last_closed: lastClosed }],
      }));
    }
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
  return fn;
}

const openBody = (fn: ReturnType<typeof vi.fn>) =>
  JSON.parse(String(fn.mock.calls.find((c) => String(c[0]).includes('/api/shifts/open'))?.[1]?.body));

describe('ShiftsPage float carry', () => {
  it('prefills the opening cash with what the drawer was last counted at', async () => {
    setup({ id: 5, status: 'open' });
    await waitFor(() => expect(screen.getByRole('button', { name: /فتح الشفت|Open shift/i })).toBeTruthy());
    const input = document.querySelector('input[inputmode="decimal"]') as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe('120'));
    expect(screen.getByTestId('last-count').textContent).toMatch(/120/);
  });

  it('opens at the prefilled count without a notice', async () => {
    const fn = setup({ id: 5, status: 'open' });
    const btn = await screen.findByRole('button', { name: /فتح الشفت|Open shift/i });
    await waitFor(() => expect(document.querySelector('input[inputmode="decimal"]')).toBeTruthy());
    const field = document.querySelector('input[inputmode="decimal"]') as HTMLInputElement;
    await waitFor(() => expect(field.value).toBe('120'));
    fireEvent.click(btn);
    await waitFor(() => expect(openBody(fn).opening_cash).toBe(120));
    expect(screen.queryByTestId('float-notice')).toBeNull();
  });

  it('names both figures when the drawer is opened at a different amount, and still opens it', async () => {
    const fn = setup({
      id: 5, status: 'open',
      float_notice: { opening_cash: 0, last_counted_cash: 120, difference: -120, last_closed_at: '2026-12-05T09:00:00', last_closed_by: { en: 'Omar Khaled', ar: 'عمر خالد' }, blocking: false },
    });
    const btn = await screen.findByRole('button', { name: /فتح الشفت|Open shift/i });
    const input = document.querySelector('input[inputmode="decimal"]') as HTMLInputElement;
    await waitFor(() => expect(input.value).toBe('120'));
    fireEvent.change(input, { target: { value: '0' } });
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByTestId('float-notice')).toBeTruthy());
    const text = screen.getByTestId('float-notice').textContent || '';
    expect(text).toMatch(/120/);
    expect(text).toMatch(/0\.00|٠٫٠٠/);
    expect(screen.queryByText(/error|خطأ/i)).toBeNull();
  });
});
