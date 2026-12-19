import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { json } from '@/test/helpers';


function setup(role: string, permissions: Record<string, unknown>) {
  const user = {
    id: 7, username: role, full_name_en: 'T', full_name_ar: 'ت', role, branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['shifts'], ...permissions },
  };
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'forbidden' }));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: !!permissions.close_shift }));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ShiftsPage /></AppProvider>);
  return fn;
}

const calls = (fn: ReturnType<typeof vi.fn>, part: string) => fn.mock.calls.filter((c) => String(c[0]).includes(part)).length;

describe('ShiftsPage staff list', () => {
  it('does not ask a cashier for /api/users (it would be 403)', async () => {
    const fn = setup('cashier', { view_staff: false, close_shift: false });
    await waitFor(() => expect(calls(fn, '/api/shifts/current')).toBeGreaterThan(0));
    expect(calls(fn, '/api/users')).toBe(0);
  });

  it('asks the shift manager for the staff list', async () => {
    const fn = setup('shift_manager', { view_staff: true, close_shift: true });
    await waitFor(() => expect(calls(fn, '/api/users')).toBeGreaterThan(0));
    expect(screen.getByText(/Shift|الشفت/)).toBeInTheDocument();
  });
});

describe('ShiftsPage handover', () => {
  it('shows the blind handover panel without any expected amount for a shift manager', async () => {
    const shift = {
      id: 3, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'shift_manager', is_responsible: true }, { id: 9, name: { en: 'P', ar: 'ص' }, role: 'pharmacist', is_responsible: false }],
      handovers: [{ id: 1, from: { en: 'X', ar: 'س' }, to: { en: 'T', ar: 'ت' }, at: new Date().toISOString() }],
      figures: { sales_total: 10, invoices: 1, by_method: [] },
    };
    const user = { id: 7, username: 'sm', full_name_en: 'T', full_name_ar: 'ت', role: 'shift_manager', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(403, { detail: 'no' }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('handover-panel')).toBeTruthy());
    expect(screen.getByTestId('handover-log').textContent).not.toMatch(/expected|متوقع/);
    expect(document.body.textContent).not.toMatch(/Expected cash in the drawer/);
  });
});

describe('ShiftsPage close summary', () => {
  it('shows which sessions ended when the shift is closed', async () => {
    const shift = { id: 3, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true,
      members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'shift_manager', is_responsible: true }], handovers: [],
      figures: { sales_total: 0, invoices: 0, by_method: [] } };
    const user = { id: 7, username: 'sm', full_name_en: 'T', full_name_ar: 'ت', role: 'shift_manager', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/close')) return Promise.resolve(json(200, { id: 3, status: 'closed', invoices: 0, sessions_ended: [{ en: 'Mona', ar: 'منى' }] }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    vi.stubGlobal('confirm', () => true);
    localStorage.setItem('pharmacore_token', 'tok');
    const { fireEvent } = await import('@testing-library/react');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await waitFor(() => screen.getByText('Close the shift'));
    const input = document.querySelectorAll('input[inputmode=decimal]')[document.querySelectorAll('input[inputmode=decimal]').length - 1] as HTMLInputElement;
    fireEvent.change(input, { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close shift' }));
    await waitFor(() => expect(screen.getByTestId('close-summary').textContent).toMatch(/Mona/));
  });
});

describe('ShiftsPage says what it did once', () => {
  // The page toasted "Shift closed" and also wrote the same sentence into a banner under it. A strict e2e selector
  // for that text then resolved to two elements whenever the toast was still up and to one after it faded, so the
  // same flow passed or failed depending on timing. The toast is the acknowledgement; the banner is for what the
  // toast cannot say, which is who the shift ended.
  it('does not print "Shift closed" twice when there is nothing more to say', async () => {
    const shift = { id: 4, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true,
      members: [{ id: 7, name: { en: 'T', ar: 'ت' }, role: 'shift_manager', is_responsible: true }], handovers: [],
      figures: { sales_total: 0, invoices: 0, by_method: [] } };
    const user = { id: 7, username: 'sm', full_name_en: 'T', full_name_ar: 'ت', role: 'shift_manager', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/close')) return Promise.resolve(json(200, { id: 4, status: 'closed', invoices: 0, sessions_ended: [{ en: 'Mona', ar: 'منى' }] }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    vi.stubGlobal('confirm', () => true);
    localStorage.setItem('pharmacore_token', 'tok');
    const { fireEvent } = await import('@testing-library/react');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await waitFor(() => screen.getByText('Close the shift'));
    const input = document.querySelectorAll('input[inputmode=decimal]')[document.querySelectorAll('input[inputmode=decimal]').length - 1] as HTMLInputElement;
    fireEvent.change(input, { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: 'Close shift' }));
    await waitFor(() => expect(screen.getByTestId('close-summary').textContent).toMatch(/Shift closed/));
    // one element carries the sentence, and it is the one that stays: the e2e selector that failed intermittently
    // matched both the toast and this banner while the toast was still up
    expect(screen.queryAllByText(/Shift closed/)).toHaveLength(1);
  });
});

describe('ShiftsPage drawer breakdown: cash paid to the authority', () => {
  it('names the cash the drawer paid the authority, so the line adds up to the expected cash', async () => {
    const shift: any = {
      id: 6, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, members: [], handovers: [], opening_cash: 1000,
      figures: { sales_total: 0, invoices: 0, by_method: [], expected_cash: 650, cash_sales: 0, cash_refunds: 0,
        cash_expenses: 0, cash_supplier_payments: 0, cash_statutory_settlements: 350 },
      by_person: [],
    };
    const user = { id: 1, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('drawer-breakdown')).toBeTruthy());
    const line = screen.getByTestId('drawer-breakdown').textContent || '';
    expect(line).toMatch(/authority/i);
    expect(line).toContain('350.00');
    // the expected cash the same card prints, so the line can be added up to it
    expect(document.body.textContent).toContain('650.00');
  });
});

describe('ShiftsPage drawer by person', () => {
  const mk = (role: string, withTable: boolean) => {
    const shift: any = {
      id: 4, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, members: [], handovers: [], opening_cash: 100, expected_cash: undefined,
      figures: { sales_total: 50, invoices: 1, by_method: [], expected_cash: 140, cash_sales: 50, cash_refunds: 0, cash_expenses: 10, cash_supplier_payments: 0 },
    };
    if (withTable) shift.by_person = [{ user_id: 5, name: { en: 'Sara', ar: 'سارة' }, session_ids: [12], cash_sales: 50, cash_refunds: 0, cash_expenses: 10, cash_supplier_payments: 0, net: 40 }];
    const user = { id: 1, username: role, full_name_en: 'T', full_name_ar: 'ت', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: role === 'admin' } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
  };

  it('shows the owner who moved cash, with session numbers', async () => {
    mk('admin', true);
    await waitFor(() => expect(screen.getByTestId('drawer-by-person')).toBeTruthy());
    expect(screen.getByTestId('drawer-by-person').textContent).toMatch(/Sara|سارة/);
    expect(screen.getByTestId('drawer-by-person').textContent).toContain('#12');
  });

  it('shows debt collections and company cash in the row, so the person adds up to the drawer', async () => {
    const shift: any = {
      id: 5, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, members: [], handovers: [], opening_cash: 100, figures: { sales_total: 50, invoices: 1, by_method: [], expected_cash: 208 },
      by_person: [{ user_id: 5, name: { en: 'Sara', ar: 'سارة' }, session_ids: [12], cash_sales: 50, cash_refunds: 0,
        cash_expenses: 10, cash_supplier_payments: 0, cash_delivery_remittances: 0, cash_debt_collections: 40,
        cash_claim_settlements: 28, net: 108 }],
    };
    const user = { id: 1, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('drawer-by-person')).toBeTruthy());
    const table = screen.getByTestId('drawer-by-person').textContent || '';
    expect(table).toContain('Other cash in');
    expect(table).toMatch(/68\.00/);
    expect(table).toMatch(/108\.00/);
  });

  it('shows nothing of the kind to a shift manager', async () => {
    mk('shift_manager', false);
    await waitFor(() => expect(screen.getByText(/Shift sales|مبيعات الشفت/)).toBeTruthy());
    expect(screen.queryByTestId('drawer-by-person')).toBeNull();
  });
});

describe('ShiftsPage cash-out approval', () => {
  const mk = (role: string, owner: boolean) => {
    const shift: any = {
      id: 8, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' }, branch_name_en: 'Main', branch_name_ar: 'ر',
      can_close: true, handovers: [], cash_outs: [], cash_out_threshold: 200,
      members: [{ id: 5, name: { en: 'T', ar: 'ت' }, role, is_responsible: true }],
      cash_out_requests: [{ id: 3, at: new Date().toISOString(), category: 'maintenance', description: 'AC repair', amount: 500, reference_no: 'R-1', by: { en: 'Sara', ar: 'سارة' }, by_id: 5, status: 'pending' }],
      figures: { sales_total: 0, invoices: 0, by_method: [] },
    };
    const user = { id: 5, username: role, full_name_en: 'T', full_name_ar: 'ت', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, manage_drawer: true, see_expected_cash: owner } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
  };

  it('owner can approve or reject a waiting cash-out', async () => {
    mk('admin', true);
    await waitFor(() => expect(screen.getByTestId('cashout-requests')).toBeTruthy());
    expect(screen.getByRole('button', { name: /Approve|موافقة/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reject|رفض/ })).toBeTruthy();
  });

  it('the requester sees the limit hint and can only cancel', async () => {
    mk('shift_manager', false);
    await waitFor(() => expect(screen.getByTestId('cashout-requests')).toBeTruthy());
    expect(screen.queryByRole('button', { name: /Approve|موافقة/ })).toBeNull();
    expect(screen.getByRole('button', { name: /Cancel request|إلغاء الطلب/ })).toBeTruthy();
    expect(screen.getByTestId('cashout-threshold-hint').textContent).toMatch(/200/);
  });
});

describe('ShiftsPage drawer actions belong to the drawer holder', () => {
  const mk = (shiftExtra: any) => {
    const shift: any = {
      id: 11, status: 'open', opened_at: new Date().toISOString(), opened_by: { en: 'A', ar: 'أ' },
      branch_name_en: 'Main', branch_name_ar: 'ر', can_close: true, handovers: [], cash_outs: [], cash_out_threshold: 200,
      cash_out_requests: [], figures: { sales_total: 0, invoices: 0, by_method: [] }, ...shiftExtra,
    };
    const user = { id: 5, username: 'ph', full_name_en: 'T', full_name_ar: 'ت', role: 'pharmacist', branch_id: 1,
      branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, manage_drawer: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/users')) return Promise.resolve(json(200, []));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift, can_open: true }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
  };

  it('offers no cash-out and no close on a drawer someone else holds, and says whose it is', async () => {
    mk({ members: [{ id: 9, name: { en: 'Other', ar: 'تاني' }, role: 'cashier', is_responsible: true }] });
    await waitFor(() => expect(screen.getByTestId('drawer-not-yours')).toBeTruthy());
    expect(screen.queryByRole('button', { name: /Record|تسجيل/ })).toBeNull();
    expect(screen.getByTestId('close-not-yours')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Close shift|قفل الشفت/ })).toBeNull();
  });

  it('still offers both to the person holding the drawer', async () => {
    mk({ members: [{ id: 5, name: { en: 'T', ar: 'ت' }, role: 'pharmacist', is_responsible: true }] });
    await waitFor(() => expect(screen.getByRole('button', { name: /Record|تسجيل/ })).toBeTruthy());
    expect(screen.getByRole('button', { name: /Close shift|قفل الشفت/ })).toBeTruthy();
    expect(screen.queryByTestId('drawer-not-yours')).toBeNull();
  });

  it('hides the cash-out form from a member who handed the drawer over', async () => {
    mk({ members: [{ id: 5, name: { en: 'T', ar: 'ت' }, role: 'pharmacist', is_responsible: false },
                   { id: 9, name: { en: 'Other', ar: 'تاني' }, role: 'cashier', is_responsible: true }],
         handovers: [{ id: 1, from: { en: 'T', ar: 'ت' }, to: { en: 'Other', ar: 'تاني' }, at: new Date().toISOString() }] });
    await waitFor(() => expect(screen.getByTestId('drawer-not-yours')).toBeTruthy());
    expect(screen.queryByRole('button', { name: /Record|تسجيل/ })).toBeNull();
  });
});

describe('ShiftsPage A4 close summary', () => {
  it('owner opens a closed shift summary with per-person rows and requests', async () => {
    const closed = { id: 4, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00', opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' }, expected_cash: 100, counted_cash: 100, difference: 0, cash_outs: [], can_reopen: false };
    const slip = {
      shift_id: 4, branch_name_en: 'Main', branch_name_ar: 'ر', opened_at: closed.opened_at, closed_at: closed.closed_at, opened_by: closed.opened_by, closed_by: closed.closed_by,
      invoices: 1, sales_total: 50, by_method: [], counted_cash: 100, cash_outs: [], opening_cash: 50, expected_cash: 100, difference: 0,
      by_person: [{ user_id: 2, name: { en: 'Omar', ar: 'عمر' }, session_ids: [1], cash_sales: 50, cash_refunds: 0, cash_expenses: 0, cash_supplier_payments: 0, net: 50 }],
      cash_out_requests: [{ id: 1, description: 'boxes', amount: 50, by: { en: 'Sara', ar: 'سارة' }, status: 'expired', decision_note: '' }],
    };
    const user = { id: 1, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/summary')) return Promise.resolve(json(200, slip));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
      if (url.includes('/api/shifts')) return Promise.resolve(json(200, [closed]));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    fireEvent.click(await screen.findByTestId('print-a4'));
    await waitFor(() => expect(screen.getByTestId('slip-by-person')).toBeTruthy());
    expect(screen.getByTestId('slip-requests').textContent).toMatch(/boxes/);
    // #2585: on a 390px phone the seven-column table is wider than the slip card; its scroller keeps each
    // figure under its own column instead of clipping at the card edge
    const table = screen.getByTestId('slip-by-person').querySelector('table');
    expect(table?.parentElement?.className).toContain('overflow-x-auto');
  });
});

describe('ShiftsPage double submit', () => {
  it('sends a single POST /api/shifts/open on a rapid double click', async () => {
    const fn = setup('shift_manager', { close_shift: true, view_staff: false });
    const btn = await screen.findByRole('button', { name: /فتح الشفت|Open shift/i });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await waitFor(() => expect(calls(fn, '/api/shifts/open')).toBe(1));
    expect(calls(fn, '/api/shifts/open')).toBe(1);
  });
});

describe('ShiftsPage Arabic-Indic digits', () => {
  it('opens the shift with the Arabic-typed opening cash and ignores unparseable text', async () => {
    const fn = setup('shift_manager', { close_shift: true, view_staff: false });
    const btn = await screen.findByRole('button', { name: /فتح الشفت|Open shift/i });
    const input = document.querySelector('input[inputmode="decimal"]') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '٧٥٠' } });
    fireEvent.change(input, { target: { value: 'abc' } });
    expect(input.value).toBe('٧٥٠');
    fireEvent.click(btn);
    await waitFor(() => expect(calls(fn, '/api/shifts/open')).toBe(1));
    const body = JSON.parse(String(fn.mock.calls.find((c) => String(c[0]).includes('/api/shifts/open'))?.[1]?.body));
    expect(body.opening_cash).toBe(750);
  });
});

describe('ShiftsPage staff close summary', () => {
  it('a pharmacist prints the redacted staff summary with returns and top items, never the owner money rows', async () => {
    const closed = { id: 4, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00', opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' }, cash_outs: [], can_reopen: false };
    const slip = {
      shift_id: 4, branch_name_en: 'Main', branch_name_ar: 'ر', opened_at: closed.opened_at, closed_at: closed.closed_at, opened_by: closed.opened_by, closed_by: closed.closed_by,
      invoices: 3, sales_total: 120, by_method: [{ method: 'cash', amount: 100 }, { method: 'card', amount: 20 }], counted_cash: 90, cash_outs: [],
      returns_total: 15, top_items: [{ name_en: 'Panadol', name_ar: 'بنادول', total: 60 }],
    };
    const user = { id: 2, username: 'pharmacist', full_name_en: 'T', full_name_ar: 'ت', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/summary')) return Promise.resolve(json(200, slip));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
      if (url.includes('/api/shifts')) return Promise.resolve(json(200, [closed]));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    fireEvent.click(await screen.findByTestId('print-slip'));
    await waitFor(() => expect(screen.getByTestId('closing-slip')).toBeTruthy());
    expect(screen.getByTestId('slip-returns').textContent).toMatch(/15/);
    expect(screen.getByTestId('slip-top-items').textContent).toMatch(/Panadol/);
    expect(screen.getByTestId('closing-slip').textContent).toMatch(/90/);
    expect(screen.queryByTestId('slip-by-person')).toBeNull();
    expect(screen.queryByText(/Expected|المتوقع/)).toBeNull();
    expect(screen.queryByText(/Drawer matches|الدرج مضبوط/)).toBeNull();
  });

  it('a slip that does not know the cash part says so instead of printing 0.00', async () => {
    // The drawer is being closed against this paper: "returns, of it cash 0.00" is a figure the pharmacist counts
    // against, and a missing field is not a zero (#2109).
    const closed = { id: 5, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00', opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' }, cash_outs: [], can_reopen: false };
    const slip = {
      shift_id: 5, branch_name_en: 'Main', branch_name_ar: 'ر', opened_at: closed.opened_at, closed_at: closed.closed_at, opened_by: closed.opened_by, closed_by: closed.closed_by,
      invoices: 3, sales_total: 120, by_method: [{ method: 'cash', amount: 100 }], counted_cash: 90, cash_outs: [],
      returns_total: 15,
    };
    const user = { id: 2, username: 'pharmacist', full_name_en: 'T', full_name_ar: 'ت', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/summary')) return Promise.resolve(json(200, slip));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
      if (url.includes('/api/shifts')) return Promise.resolve(json(200, [closed]));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    fireEvent.click(await screen.findByTestId('print-slip'));
    await waitFor(() => expect(screen.getByTestId('closing-slip')).toBeTruthy());
    const cashRow = screen.getByTestId('slip-returns-cash').textContent || '';
    expect(cashRow.endsWith('—')).toBe(true);
    expect(cashRow).not.toMatch(/0\.00/);
  });

  it('prints a return that is still waiting for the owner, so the drawer does not close "balanced" holding it', async () => {
    // The pharmacist asked for the return, the owner has not answered, and the customer has gone home. The money is
    // still in the drawer and owed: a slip that says nothing reads as a clean shift (#2013).
    const closed = { id: 6, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00', opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' }, cash_outs: [], can_reopen: false };
    const slip = {
      shift_id: 6, branch_name_en: 'Main', branch_name_ar: 'ر', opened_at: closed.opened_at, closed_at: closed.closed_at, opened_by: closed.opened_by, closed_by: closed.closed_by,
      invoices: 1, sales_total: 268, by_method: [{ method: 'cash', amount: 268 }], counted_cash: 368, cash_outs: [], returns_total: 0,
      pending_returns: { count: 1, total: 268, items: [{ id: 3, amount: 268, invoice_number: 'INV-2026-1062', refund_method: 'cash', requested_by: { en: 'Sara', ar: 'سارة' }, reason: 'swapped' }] },
      returns_from_earlier_shifts: [],
    };
    const user = { id: 2, username: 'pharmacist', full_name_en: 'T', full_name_ar: 'ت', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/summary')) return Promise.resolve(json(200, slip));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
      if (url.includes('/api/shifts')) return Promise.resolve(json(200, [closed]));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    fireEvent.click(await screen.findByTestId('print-slip'));
    await waitFor(() => expect(screen.getByTestId('closing-slip')).toBeTruthy());
    const block = screen.getByTestId('slip-pending-returns').textContent || '';
    expect(block).toMatch(/268/);
    expect(block).toMatch(/INV-2026-1062/);
    expect(block).toMatch(/waiting for the owner/i);
  });

  it('counts the returned units that did not go back on the shelf', async () => {
    const closed = { id: 8, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00', opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' }, cash_outs: [], can_reopen: false };
    const slip = {
      shift_id: 8, branch_name_en: 'Main', branch_name_ar: 'ر', opened_at: closed.opened_at, closed_at: closed.closed_at, opened_by: closed.opened_by, closed_by: closed.closed_by,
      invoices: 0, sales_total: 0, by_method: [], counted_cash: 232, cash_outs: [], returns_total: 268,
      returns: { total: 268, cash: 268, insurance: 0, debt_cancelled: 0, not_sellable_count: 2, not_sellable_amount: 75 },
      pending_returns: { count: 0, total: 0, items: [] },
    };
    const user = { id: 1, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/summary')) return Promise.resolve(json(200, slip));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
      if (url.includes('/api/shifts')) return Promise.resolve(json(200, [closed]));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    fireEvent.click(await screen.findByTestId('print-a4'));
    await waitFor(() => expect(screen.getByTestId('slip-returns-not-sellable')).toBeTruthy());
    const block = screen.getByTestId('slip-returns-not-sellable').textContent || '';
    expect(block).toMatch(/2 unit/);
    expect(block).toMatch(/75/);
    expect(block).toMatch(/damaged, opened or expired/);
  });

  it('says which shift asked for a return this drawer paid', async () => {
    const closed = { id: 7, status: 'closed', opened_at: '2026-11-26T08:00:00', closed_at: '2026-11-26T16:00:00', opened_by: { en: 'A', ar: 'أ' }, closed_by: { en: 'A', ar: 'أ' }, cash_outs: [], can_reopen: false };
    const slip = {
      shift_id: 7, branch_name_en: 'Main', branch_name_ar: 'ر', opened_at: closed.opened_at, closed_at: closed.closed_at, opened_by: closed.opened_by, closed_by: closed.closed_by,
      invoices: 0, sales_total: 0, by_method: [], counted_cash: 232, cash_outs: [], returns_total: 268, returns: { total: 268, cash: 268, insurance: 0, debt_cancelled: 0 },
      pending_returns: { count: 0, total: 0, items: [] },
      returns_from_earlier_shifts: [{ id: 1, from_shift_id: 6, amount: 268, sale_return_id: 9 }],
    };
    const user = { id: 1, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '', permissions: { pages: ['shifts'], close_shift: true, see_expected_cash: true } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/summary')) return Promise.resolve(json(200, slip));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { branch_id: 1, shift: null, can_open: true }));
      if (url.includes('/api/shifts')) return Promise.resolve(json(200, [closed]));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ShiftsPage /></AppProvider>);
    fireEvent.click(await screen.findByTestId('print-a4'));
    await waitFor(() => expect(screen.getByTestId('slip-returns-from-earlier')).toBeTruthy());
    const block = screen.getByTestId('slip-returns-from-earlier').textContent || '';
    expect(block).toMatch(/#6/);
    expect(block).toMatch(/268/);
    expect(screen.queryByTestId('slip-pending-returns')).toBeNull();
  });
});
