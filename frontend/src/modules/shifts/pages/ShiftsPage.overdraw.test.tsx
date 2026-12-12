import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

// A payout larger than the cash the drawer holds is recorded, and the toast names the figure it leaves the drawer
// at. The server computes the warning (tests/test_cashout_overdraw_warning.py); this asserts the cashier is told.
describe('ShiftsPage cash-out overdraw warning', () => {
  const mk = () => {
    const shift: any = {
      id: 9, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' },
      branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true, handovers: [], cash_outs: [],
      cash_out_threshold: 200, cash_out_requests: [],
      members: [{ id: 5, name: { en: 'T', ar: 'ت' }, role: 'admin', is_responsible: true }],
      figures: { sales_total: 0, invoices: 0, by_method: [], expected_cash: 100 },
    };
    const user = {
      id: 5, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1,
      branch_name_en: 'M', branch_name_ar: 'م', email: '',
      permissions: { pages: ['shifts'], close_shift: true, manage_drawer: true, see_expected_cash: true },
    };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      if (url.includes('/cash-out')) {
        return Promise.resolve(json(200, {
          id: 4, amount: 350,
          warning: { expected_cash: 100, amount: 350, shortfall: 250, blocking: false },
          cash_outs: [], requests: [],
        }));
      }
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
  };

  it('says what the drawer held when the payout is larger', async () => {
    mk();
    const desc = await screen.findByLabelText(/سبب المصروف|Cash-out description/);
    fireEvent.change(desc, { target: { value: 'electricity bill' } });
    const amount = screen.getByLabelText(/مبلغ المصروف|Cash-out amount/);
    fireEvent.change(amount, { target: { value: '350' } });
    const record = screen.getByRole('button', { name: /تسجيل|Record/ });
    await waitFor(() => expect((record as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(record);
    await waitFor(() => {
      expect(screen.getByText(/short by|المبلغ أكبر/)).toBeInTheDocument();
    });
  });
});
