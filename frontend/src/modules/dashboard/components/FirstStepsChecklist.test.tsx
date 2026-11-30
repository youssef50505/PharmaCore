import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FirstStepsChecklist } from '@/modules/dashboard/components/FirstStepsChecklist';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'owner', role: 'admin', full_name_en: 'O', full_name_ar: 'م', branch_id: 1, permissions: {} };

function mock(over: { meds?: number; users?: number; shifts?: any[]; rev?: number }) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/dashboard/summary')) return Promise.resolve(json(200, { kpis: { total_medicines: over.meds ?? 0 } }));
    if (url.includes('/api/users')) return Promise.resolve(json(200, Array.from({ length: over.users ?? 1 }, (_, i) => ({ id: i + 1 }))));
    if (url.includes('/api/shifts')) return Promise.resolve(json(200, over.shifts ?? []));
    if (url.includes('/api/kpi/owner')) return Promise.resolve(json(200, { trend: [{ date: 'd', revenue: over.rev ?? 0 }] }));
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
}

describe('FirstStepsChecklist', () => {
  it('shows 5 open steps for a brand-new pharmacy and can be dismissed', async () => {
    localStorage.removeItem('pharmacore_first_steps_dismissed');
    mock({});
    render(<AppProvider><FirstStepsChecklist medicines={0} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('first-steps')).toBeInTheDocument());
    expect(screen.getByText(/فاضل ٥ من ٥/)).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/api/dashboard/summary'))).toBe(false);
    fireEvent.click(screen.getByTestId('first-steps-dismiss'));
    expect(screen.queryByTestId('first-steps')).toBeNull();
    expect(localStorage.getItem('pharmacore_first_steps_dismissed')).toBe('1');
  });

  it('ticks finished steps and hides itself when everything is done', async () => {
    localStorage.removeItem('pharmacore_first_steps_dismissed');
    mock({ meds: 3, users: 2, shifts: [{ status: 'open' }], rev: 50 });
    const { unmount } = render(<AppProvider><FirstStepsChecklist medicines={3} /></AppProvider>);
    await waitFor(() => expect(screen.getByText(/فاضل ١ من ٥/)).toBeInTheDocument());
    unmount();
    mock({ meds: 3, users: 2, shifts: [{ status: 'closed' }], rev: 50 });
    render(<AppProvider><FirstStepsChecklist medicines={3} /></AppProvider>);
    await new Promise((r) => setTimeout(r, 200));
    expect(screen.queryByTestId('first-steps')).toBeNull();
  });
});
