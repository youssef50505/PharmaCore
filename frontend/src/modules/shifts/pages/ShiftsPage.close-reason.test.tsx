import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

// #1199: the owner closing a drawer they did not open has to send close_reason, and the two 409s the close can
// return have to read differently - one is "this is someone else's drawer", the other is "the count does not match".
const owner = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true },
};

const shiftOf = (members: any[]) => ({
  id: 5, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'Cashier', ar: 'كاشير' },
  branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true, opening_cash: 100,
  members, handovers: [], figures: { sales_total: 0, invoices: 0, by_method: [] },
});

const renderPage = async (members: any[], closeResponse: any) => {
  const calls: any[] = [];
  const shift = shiftOf(members);
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, owner));
    if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/close')) {
      calls.push({ url, body: JSON.parse(init?.body || '{}') });
      return Promise.resolve(closeResponse);
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
  await screen.findByRole('button', { name: /Close shift|قفل الشفت/ });
  const box = screen.queryByTestId('close-reason');
  if (box) fireEvent.change(box, { target: { value: 'counted it for her at the end of the day' } });
  fireEvent.change(screen.getByLabelText(/Counted cash|الكاش المعدود/) as HTMLInputElement, { target: { value: '230' } });
  return { calls, box };
};

describe('ShiftsPage close reason for a drawer the owner did not open', () => {
  it('sends close_reason with the close when the owner closes someone else\'s drawer', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { calls } = await renderPage(
      [{ id: 9, name: { en: 'Pharmacist', ar: 'ص' }, role: 'pharmacist', is_responsible: true }],
      json(200, { slip: null, sessions_ended: [] }),
    );
    fireEvent.click(screen.getByRole('button', { name: /Close shift|قفل الشفت/ }));
    await waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0].body.close_reason).toBe('counted it for her at the end of the day');
    expect(calls[0].body.difference_reason).toBe('');
    confirmSpy.mockRestore();
  });

  it('says "someone else\'s drawer" when the server refuses with close_reason_required', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await renderPage(
      [{ id: 9, name: { en: 'Pharmacist', ar: 'ص' }, role: 'pharmacist', is_responsible: true }],
      json(409, { detail: "close_reason_required: you are closing someone else's drawer, write the reason.", code: 'close_reason_required' }),
    );
    fireEvent.click(screen.getByRole('button', { name: /Close shift|قفل الشفت/ }));
    await waitFor(() => expect(screen.getByText(/You are closing someone else's drawer|انت بتقفل درج حد تاني/)).toBeTruthy());
    expect(screen.queryByText(/The drawer does not match|الدرج مش مطابق/)).toBeNull();
    expect(screen.getByTestId('close-reason')).toBeTruthy();
    confirmSpy.mockRestore();
  });

  it('still asks for the shortage reason, not the close reason, when the count does not match', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await renderPage(
      [{ id: 1, name: { en: 'Owner', ar: 'م' }, role: 'admin', is_responsible: true }],
      json(409, { detail: 'reason_required: the drawer does not match, write the reason.', code: 'reason_required' }),
    );
    fireEvent.click(screen.getByRole('button', { name: /Close shift|قفل الشفت/ }));
    await waitFor(() => expect(screen.getByText(/The drawer does not match|الدرج مش مطابق/)).toBeTruthy());
    expect(screen.queryByTestId('close-reason')).toBeNull();
    confirmSpy.mockRestore();
  });
});
