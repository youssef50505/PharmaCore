import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

// TC-SH-UI-01: a refused handover count asks for the reason in the handover form only, not in the close form.
describe('ShiftsPage shortage reason', () => {
  it('shows the reason field under the handover when the handover count does not match', async () => {
    const shift = {
      id: 3, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'shift_manager', is_responsible: true }, { id: 9, name: { en: 'P', ar: 'ص' }, role: 'pharmacist', is_responsible: false }],
      handovers: [], figures: { sales_total: 0, invoices: 0, by_method: [] },
    };
    const user = { id: 7, username: 'sm', full_name_en: 'T', full_name_ar: 'ت', role: 'shift_manager', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
      if (url.includes('/handover')) return Promise.resolve(json(409, { detail: 'reason_required', code: 'reason_required' }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    const panel = await screen.findByTestId('handover-panel');
    const select = panel.querySelector('select') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: '9' } });
    fireEvent.change(panel.querySelector('input[inputmode=decimal]') as HTMLInputElement, { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: /Hand over|تسليم الدرج/ }));
    await waitFor(() => expect(panel.querySelectorAll('input:not([inputmode=decimal])').length).toBe(1));
    expect(screen.getAllByText(/Reason for the shortage|سبب العجز/).length).toBe(1);
  });
});
