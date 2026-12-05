import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

// The owner's row for a reopened drawer says who reopened it, not only the reason.
const owner = { id: 1, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true } };

const mk = (row: any) => {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, owner));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
    if (url.includes('/api/shifts')) return Promise.resolve(json(200, [row]));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
};

const closed = {
  id: 4, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00',
  opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' },
  expected_cash: 130, counted_cash: 120, difference: -10, cash_outs: [], can_reopen: false,
  difference_reason: 'ten short', reopened_at: '2026-11-26T17:00:00',
  reopen_reason: 'the second cashier recounted the drawer',
};

describe('ShiftsPage reopened drawer row', () => {
  it('names the person who reopened it next to the reason', async () => {
    mk({ ...closed, reopened_by: { en: 'Dr. Ahmed Hassan', ar: 'د. أحمد حسن' } });
    await waitFor(() => expect(screen.getByText(/the second cashier recounted the drawer/)).toBeTruthy());
    expect(screen.getByText(/reopened by Dr\. Ahmed Hassan/)).toBeTruthy();
  });

  it('still shows the reason when the API has no name', async () => {
    mk(closed);
    await waitFor(() => expect(screen.getByText(/the second cashier recounted the drawer/)).toBeTruthy());
    expect(screen.queryByText(/reopened by/)).toBeNull();
  });
});
