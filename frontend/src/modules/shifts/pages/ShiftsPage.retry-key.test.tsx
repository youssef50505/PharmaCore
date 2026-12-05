import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

const keyOf = (init: any) => String(new Headers(init.headers).get('Idempotency-Key'));

// The network drops after the server took the cash out of the drawer; the cashier taps Record again.
// Same Idempotency-Key, so the drawer is not charged twice.
describe('ShiftsPage cash-out retry after a dropped connection', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  it('reuses the Idempotency-Key when the same cash-out is recorded again after a network failure', async () => {
    const shift = {
      id: 3, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, handovers: [], cash_outs: [], cash_out_threshold: 200, figures: { sales_total: 0, invoices: 0, by_method: [] },
      members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'assistant', is_responsible: true }],  // this user holds the drawer
    };
    const me = { id: 7, username: 'a', full_name_en: 'T', full_name_ar: 'ت', role: 'assistant', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, manage_drawer: true } };
    const writes: any[] = [];
    let failed = false;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/cash-out') && init?.method === 'POST') {
        writes.push({ url, init });
        if (!failed) { failed = true; return Promise.reject(new TypeError('Failed to fetch')); }
        return Promise.resolve(json(200, { id: 1, amount: 40, cash_outs: [], requests: [] }));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
      if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    const u = userEvent.setup();
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await u.type(await screen.findByLabelText('Cash-out description'), 'Electricity bill');
    fireEvent.change(screen.getByLabelText('Cash-out amount'), { target: { value: '40' } });
    const rec = () => screen.getByTestId('cashout-panel').querySelector('button')!;
    await u.click(rec());
    await waitFor(() => expect(writes).toHaveLength(1));
    await waitFor(() => expect(rec()).toBeEnabled());
    await u.click(rec());
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(keyOf(writes[1].init)).toBe(keyOf(writes[0].init));
  });
});
