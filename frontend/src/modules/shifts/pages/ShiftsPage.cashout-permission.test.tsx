import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

// TC-SH-UI-02: the cash-out form is for the roles the server lets record one (manage_drawer), not every closer.
describe('ShiftsPage cash-out panel permission', () => {
  const open = async (manageDrawer: boolean) => {
    const shift = {
      id: 3, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, handovers: [], cash_outs: [], cash_out_threshold: 200, figures: { sales_total: 0, invoices: 0, by_method: [] },
      members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'assistant', is_responsible: true }],  // this user holds the drawer
    };
    const user = { id: 7, username: 'a', full_name_en: 'T', full_name_ar: 'ت', role: 'assistant', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, manage_drawer: manageDrawer } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await screen.findByText(/Close the shift|قفل الشفت/);
  };
  it('hides the cash-out form from a closer who may not record cash-outs (the server would answer 403)', async () => {
    await open(false);
    expect(screen.queryByTestId('cashout-panel')).toBeNull();
  });
  it('shows it to a role with manage_drawer', async () => {
    await open(true);
    expect(screen.getByTestId('cashout-panel')).toBeTruthy();
  });
});
