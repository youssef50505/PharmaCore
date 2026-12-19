import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FirstStepsChecklist } from '@/modules/dashboard/components/FirstStepsChecklist';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'رئيسي', email: 'a@b.c' };

function setup({ users, shifts, trend }: { users: any[]; shifts: any[]; trend: any[] }) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/users')) return Promise.resolve(json(200, users));
    if (url.includes('/api/shifts')) return Promise.resolve(json(200, shifts));
    if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, { trend }));
    return Promise.resolve(json(200, []));
  }));
}

describe('FirstStepsChecklist', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  // The card exists for a brand-new pharmacy's first run. The demo database completes every step and the card
  // hides itself, which is right - but if the hiding condition is wrong it hides for a new install too and nobody
  // finds out until someone installs the product fresh. This is the case that has to keep working.
  it('shows every step on an empty pharmacy', async () => {
    setup({ users: [ADMIN], shifts: [], trend: [] });
    render(<AppProvider><FirstStepsChecklist medicines={0} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('first-steps')).toBeInTheDocument());
    expect(screen.getByText(/Start here/)).toBeInTheDocument();
    expect(screen.getByText(/5 of 5 left/)).toBeInTheDocument();
    expect(screen.getByText('Add your first employee')).toBeInTheDocument();
    expect(screen.getByText('Open your first shift')).toBeInTheDocument();
  });

  // Kept from the test this file replaced: the card can be put away, and putting it away is a local
  // decision - it must not reach for the dashboard summary to do it.
  it('can be dismissed without calling the dashboard summary', async () => {
    setup({ users: [ADMIN], shifts: [], trend: [] });
    render(<AppProvider><FirstStepsChecklist medicines={0} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('first-steps')).toBeInTheDocument());
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/api/dashboard/summary'))).toBe(false);
    fireEvent.click(screen.getByTestId('first-steps-dismiss'));
    expect(screen.queryByTestId('first-steps')).toBeNull();
    expect(localStorage.getItem('pharmacore_first_steps_dismissed')).toBe('1');
  });

  it('disappears once every step is done', async () => {
    setup({
      users: [ADMIN, { ...ADMIN, id: 2, username: 'pharmacist' }],
      shifts: [{ id: 1, status: 'closed' }],
      trend: [{ day: '2026-12-01', revenue: 100 }],
    });
    render(<AppProvider><FirstStepsChecklist medicines={3} /></AppProvider>);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByTestId('first-steps')).toBeNull();
  });
});
