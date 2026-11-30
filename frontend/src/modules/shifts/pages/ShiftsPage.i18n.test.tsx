import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { DailyClosing } from '@/modules/shifts/components/DailyClosing';
import { json } from '@/test/helpers';

const USER = { id: 7, username: 'sm', full_name_en: 'T', full_name_ar: 'ت', role: 'shift_manager', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
const SHIFT = {
  id: 3, status: 'open', opened_at: '2026-11-27T09:05:00', opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true,
  members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'shift_manager', is_responsible: true }],
  handovers: [{ id: 1, from: { en: 'X', ar: 'س' }, to: { en: 'T', ar: 'ت' }, at: '2026-11-27T12:30:00' }],
  figures: { sales_total: 10, invoices: 1, by_method: [] },
};

function mountShifts(lang: string) {
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: SHIFT, can_open: true }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><ShiftsPage /></AppProvider>);
}

describe('Shifts i18n (TC-SHIFT-I18N-01..04)', () => {
  beforeEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

  it('TC-SHIFT-I18N-01: Arabic handover log date and time use Arabic-Indic digits', async () => {
    mountShifts('ar');
    const log = await screen.findByTestId('handover-log');
    expect(log.textContent).toMatch(/[٠-٩]/);
    expect(log.textContent).not.toMatch(/[0-9]/);
  });

  it('TC-SHIFT-I18N-02: English handover log is Latin dd/mm/yyyy 24h, independent of the browser locale', async () => {
    mountShifts('en');
    const log = await screen.findByTestId('handover-log');
    expect(log.textContent).toMatch(/27\/11\/2026 12:30/);
    expect(log.textContent).not.toMatch(/[٠-٩]/);
  });

  it('TC-SHIFT-I18N-03: Arabic daily closing shows return count and shift number in Arabic digits', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    const closing = {
      day: '2026-11-27', branch_id: null,
      sales: { invoices: 4, gross: 200, by_method: [] }, returns: { count: 3, total: 20, cash: 20 },
      expenses: { count: 0, total: 0, cash: 0, supplier_payments_total: 0, supplier_payments_cash: 0 }, net_sales: 180,
      shifts: [{ id: 17, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', status: 'closed', opened_at: '2026-11-27T09:00:00', closed_at: '2026-11-27T17:00:00', opened_by: { en: 'O', ar: 'م' }, closed_by: { en: 'O', ar: 'م' }, opening_cash: 0, expected_cash: 0, counted_cash: 0, difference: 0, reason: '' }],
      reconciliation: { closed_shifts: 1, open_shifts: 0, expected_cash: 0, counted_cash: 0, variance: 0, net_cash_recorded: 0, cash_sales_outside_shifts: 0, cash_expenses_outside_shifts: 0, balanced: true },
    };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { ...USER, role: 'admin' }));
      if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(200, closing));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><DailyClosing /></AppProvider>);
    await waitFor(() => expect(screen.getByText(/#١٧/)).toBeTruthy());
    expect(screen.getByText(/\(٣\)/)).toBeTruthy();
  });

  it('TC-SHIFT-I18N-04: English daily closing keeps Latin digits', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { ...USER, role: 'admin' }));
      if (url.includes('/api/finance/daily-closing')) return Promise.resolve(json(200, { day: '2026-11-27', branch_id: null, sales: { invoices: 0, gross: 0, by_method: [] }, returns: { count: 3, total: 0, cash: 0 }, expenses: { count: 0, total: 0, cash: 0, supplier_payments_total: 0, supplier_payments_cash: 0 }, net_sales: 0, shifts: [{ id: 17, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'ر', status: 'open', opened_at: '2026-11-27T09:00:00', closed_at: null, opened_by: { en: 'O', ar: 'م' }, closed_by: null, opening_cash: 0, expected_cash: 0, counted_cash: null, difference: null, reason: '' }], reconciliation: { closed_shifts: 0, open_shifts: 1, expected_cash: 0, counted_cash: 0, variance: 0, net_cash_recorded: 0, cash_sales_outside_shifts: 0, cash_expenses_outside_shifts: 0, balanced: true } }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><DailyClosing /></AppProvider>);
    await waitFor(() => expect(screen.getByText(/#17/)).toBeTruthy());
    expect(screen.getByText(/\(3\)/)).toBeTruthy();
  });
});
