import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';

// #1705: the sheet the owner signs reports the whole shift from open to close - every tenure with its own sales and
// its own count, the handover difference carried, the variance measured against the shift's own expected cash, and
// the close a reopen preserved. The old slip reported only the last tenure: 0 invoices and the last cashier's name.
const owner = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true },
};

const SLIP = {
  shift_id: 5, branch_name_en: 'Main', branch_name_ar: 'الفرع', register_name: 'Main',
  opened_at: '2026-12-07T08:00:00', closed_at: '2026-12-07T20:00:00',
  opened_by: { en: 'Cashier', ar: 'كاشير' }, closed_by: { en: 'Pharmacist', ar: 'صيدلي' },
  invoices: 1, invoices_rung: 1, gross_sales: 46, sales_total: 46, by_method: [{ method: 'cash', amount: 46 }],
  counted_cash: 266, notes: '', cash_outs: [], returns_total: 0, top_items: [],
  returns: { total: 0, cash: 0, insurance: 0, debt_cancelled: 0 },
  opening_cash: 200, expected_cash: 226, difference: 40, difference_reason: '40 over after the handover',
  cash_sales: 46, cash_refunds: 0, by_person: [{ user_id: 9, name: { en: 'Cashier', ar: 'كاشير' }, session_ids: [], cash_sales: 46, cash_refunds: 0, cash_expenses: 0, cash_supplier_payments: 0, cash_delivery_remittances: 0, cash_debt_collections: 0, cash_claim_settlements: 0, net: 46 }],
  cash_out_requests: [],
  shift_expected_cash: 246, shift_difference: 20,
  handover_difference_total: -20, last_segment_difference: 40,
  segments: [
    { index: 1, handover_id: 3, holder: { en: 'Cashier', ar: 'كاشير' }, next: { en: 'Pharmacist', ar: 'صيدلي' },
      started_at: '2026-12-07T08:00:00', ended_at: '2026-12-07T14:00:00', opening_cash: 200, invoices: 1, invoices_rung: 1,
      gross_sales: 46, sales_total: 46, cash_sales: 46, cash_refunds: 0, cash_expenses: 0,
      expected_cash: 246, counted_cash: 226, difference: -20, difference_reason: '20 missing at handover', counted_by_handover: true },
    { index: 2, handover_id: null, holder: { en: 'Pharmacist', ar: 'صيدلي' }, next: null,
      started_at: '2026-12-07T14:00:00', ended_at: '2026-12-07T20:00:00', opening_cash: 226, invoices: 0, invoices_rung: 0,
      gross_sales: 0, sales_total: 0, cash_sales: 0, cash_refunds: 0, cash_expenses: 0,
      expected_cash: 226, counted_cash: 266, difference: 40, difference_reason: '40 over after the handover', counted_by_handover: false },
  ],
  handovers: [
    { handover_id: 3, at: '2026-12-07T14:00:00', from: { en: 'Cashier', ar: 'كاشير' }, to: { en: 'Pharmacist', ar: 'صيدلي' },
      expected_cash: 246, counted_cash: 226, difference: -20, reason: '20 missing at handover' },
  ],
  previous_close: { expected_cash: 246, counted_cash: 226, difference: -20, reopened_at: '2026-12-07T20:05:00', reopen_reason: 'the cashier found the 20.00' },
  drawer: { opening: 200, cash_sales: 46, other_cash_in: 0, refunds_cash: 0, expenses_cash: 0, supplier_cash: 0,
    statutory_cash: 0, expected: 246, counted: 266, difference: 20, handover_difference_total: -20, last_segment_difference: 40 },
};

const renderClosed = async () => {
  const shift = {
    id: 5, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'Cashier', ar: 'كاشير' },
    branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true, opening_cash: 200,
    members: [{ id: 9, name: { en: 'Cashier', ar: 'كاشير' }, role: 'cashier', is_responsible: true }],
    handovers: [], figures: { sales_total: 46, invoices: 1, by_method: [] },
  };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, owner));
    if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
    if (url.includes('/close')) return Promise.resolve(json(200, { slip: SLIP, sessions_ended: [] }));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
  await screen.findByRole('button', { name: /Close shift|قفل الشفت/ });
  fireEvent.change(screen.getByLabelText(/Counted cash|الكاش المعدود/) as HTMLInputElement, { target: { value: '266' } });
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  fireEvent.click(screen.getByRole('button', { name: /Close shift|قفل الشفت/ }));
  await screen.findByTestId('closing-slip');
};

describe('ShiftsPage closing slip for a shift with a handover', () => {
  it('prints every tenure with its own sales and its own count', async () => {
    await renderClosed();
    const segments = screen.getByTestId('slip-segments');
    expect(segments.textContent).toContain('EGP 46.00');   // the first tenure's cash sale
    expect(segments.textContent).toContain('EGP 246.00');  // its expected cash
    expect(segments.textContent).toContain('EGP 226.00');  // its count, 20 short
    expect(segments.textContent).toContain('-EGP 20.00');
    expect(segments.textContent).toContain('EGP 266.00');  // the last tenure's count
    expect(segments.textContent).toContain('EGP 40.00');
    expect(screen.getByTestId('slip-handover-reasons').textContent).toContain('20 missing at handover');
  });

  it('measures the variance against the shift and shows the handover difference inside it', async () => {
    await renderClosed();
    // the drawer block is the whole shift: opening float 200, expected 246, counted 266, 20 over
    expect(screen.getByTestId('slip-drawer-opening').textContent).toContain('EGP 200.00');
    expect(screen.getByTestId('slip-drawer-expected').textContent).toContain('EGP 246.00');
    expect(screen.getByTestId('slip-drawer-variance').textContent).toMatch(/Surplus/);
    expect(screen.getByTestId('slip-drawer-variance').textContent).toContain('EGP 20.00');
    const split = screen.getByTestId('slip-drawer-handover-split');
    expect(split.textContent).toContain('-EGP 20.00');
    expect(split.textContent).toContain('EGP 40.00');
  });

  it('names the two differences on the paper: the closing variance at the top, the drawer figure at the last count', async () => {
    await renderClosed();
    // the parent asked for the two figures to be told apart on the printed slip (#1721)
    const top = screen.getByTestId('slip-closing-variance');
    expect(top.textContent).toContain('Closing variance');
    expect(top.textContent).toContain('EGP 20.00');  // 266 counted against the shift's 246 expected
    const drawer = screen.getByTestId('slip-drawer-variance');
    expect(drawer.textContent).toContain('at the last count');
    expect(drawer.textContent).toContain('EGP 20.00');
  });

  it('prints the close a reopen preserved, with its own difference', async () => {
    await renderClosed();
    const previous = screen.getByTestId('slip-previous-close');
    expect(previous.textContent).toContain('EGP 226.00');
    expect(previous.textContent).toContain('-EGP 20.00');
    expect(previous.textContent).toContain('the cashier found the 20.00');
  });
});
