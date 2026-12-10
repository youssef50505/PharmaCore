import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { LedgerPage, translateMemo } from '@/modules/finance/pages/LedgerPage';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['ledger'] } };
const TB = {
  date_from: '2026-11-01', date_to: '2026-11-30', branch_id: null, opening_balances_recorded: false,
  accounts: [
    { code: '1000', name_en: 'Cash', name_ar: 'الخزنة', type: 'asset', debit: 1150, credit: 0, balance: 1150 },
    { code: '4000', name_en: 'Sales', name_ar: 'المبيعات', type: 'income', debit: 0, credit: 1000, balance: -1000 },
    { code: '2100', name_en: 'VAT payable', name_ar: 'ضريبة القيمة المضافة المستحقة', type: 'liability', debit: 0, credit: 150, balance: -150 },
  ],
  total_debit: 1150, total_credit: 1150, balanced: true, net_income: 1000,
};
const JOURNAL = { entries: [{ date: '2026-11-02', source: 'sales', memo: 'Sales (cash) x3', lines: [{ account: '1000', debit: 1150, credit: 0 }, { account: '4000', debit: 0, credit: 1000 }, { account: '2100', debit: 0, credit: 150 }] }] };
const ACCOUNTS = [{ code: '1000', name_en: 'Cash', name_ar: 'الخزنة', type: 'asset' }, { code: '4000', name_en: 'Sales', name_ar: 'المبيعات', type: 'income' }];

const BS = { as_of: '2026-11-30', opening_balances_recorded: false, opening_as_of: null,
  assets: [{ code: '1000', name_en: 'Cash', name_ar: 'الخزنة', amount: 500 }], total_assets: 500,
  liabilities: [{ code: '2100', name_en: 'VAT payable', name_ar: 'ضريبة', amount: 100 }], total_liabilities: 100,
  equity: { opening_equity: 0, profit_since_opening: 400, total: 400 }, balanced: true };
let PERIODS: any[] = [{ month: '2026-10', closed_at: '2026-11-02T10:00:00', note: 'ok', summary: { revenue: 9000, net_income: 1200 } }];

function setup(tb: any = TB, journal: any = JOURNAL, extra: React.ReactNode = null, bs: any = BS) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(tb ? 200 : 403, tb ?? { detail: 'no' }));
    if (url.includes('/api/ledger/cash-flow')) return Promise.resolve(json(200, { opening_known: false, opening: 0, lines: [{ source: 'sales', inflow: 1150, outflow: 0, net: 1150 }, { source: 'purchases', inflow: 0, outflow: 300, net: -300 }, { source: 'delivery_remittances', inflow: 40, outflow: 0, net: 40 }, { source: 'opening', inflow: 500, outflow: 0, net: 500 }], net_change: 1390, closing: 1390 }));
    if (url.includes('/api/ledger/journal')) return Promise.resolve(json(200, journal));
    if (url.includes('/api/ledger/balance-sheet')) return Promise.resolve(json(200, bs));
    if (url.includes('/api/ledger/reconciliation')) return Promise.resolve(json(200, { payables: { ledger: 100, suppliers: 100, difference: 0, matches: true }, receivables: { ledger: 500, customers: 450, difference: 50, matches: false }, insurance: { ledger: 240, claims: 240, difference: 0, matches: true } }));
    if (url.includes('/api/ledger/opening-balances')) return Promise.resolve(json(200, { recorded: false }));
    // the opening stock figure is read from the stock records, never typed (#1720)
    if (url.includes('/api/ledger/stock-value')) return Promise.resolve(json(200, { as_of: '2026-11-30', stock_value: 0, batch_rows: 3, has_records: true, unvalued_batches: 0, comparable: true }));
    if (url.includes('/api/ledger/periods')) return Promise.resolve(json(200, PERIODS));
    if (url.includes('/api/ledger/accounts')) return Promise.resolve(json(200, ACCOUNTS));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider>{extra}<LedgerPage /></AppProvider>);
  return calls;
}

describe('LedgerPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows the trial balance with totals, balanced flag, net income and the opening-balance note', async () => {
    setup();
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.getByText('Balanced')).toBeInTheDocument();
    expect(screen.getByText(/Opening balances are not recorded/)).toBeInTheDocument();
    expect(screen.getByText(/Net income/)).toBeInTheDocument();
  });

  it('says amounts are movement only when the opening balances are recorded but outside this view', async () => {
    setup({ ...TB, opening_balances_recorded: true, opening_included: false, opening_as_of: '2026-10-01' });
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.queryByText(/Opening balances are not recorded/)).toBeNull();
    expect(screen.getByText(/movement only/)).toBeInTheDocument();
  });

  it('shows no opening note when the opening balances are part of the view', async () => {
    setup({ ...TB, opening_balances_recorded: true, opening_included: true });
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.queryByText(/movement only/)).toBeNull();
    expect(screen.queryByText(/Opening balances are not recorded/)).toBeNull();
  });

  it('shows the balance brought forward beside the period movement when the report carries one', async () => {
    setup({ ...TB, opening_balances_recorded: true, carried_forward: true, carried_forward_from: '2026-10-31',
      accounts: [{ code: '1000', name_en: 'Cash', name_ar: 'الخزنة', type: 'asset', opening_balance: 5000, debit: 0, credit: 300, period_balance: -300, balance: 4700 }] });
    expect(await screen.findByText('Cash')).toBeInTheDocument();
    expect(screen.getByText(/Brought forward from 2026-10-31/)).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Opening' })).toBeInTheDocument();
    expect(screen.queryByText(/movement only/)).toBeNull();
  });

  it('shows an empty state when the period has no entries', async () => {
    setup({ ...TB, accounts: [], total_debit: 0, total_credit: 0, net_income: 0 });
    expect(await screen.findByText('No entries in this period.')).toBeInTheDocument();
  });

  it('shows a retry block when the report cannot be loaded', async () => {
    setup(null);
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('lists journal entries with account names and the source label', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Journal' }));
    expect(await screen.findByText(/Sales \(cash\) x3/)).toBeInTheDocument();
    expect(calls.some((c) => c.includes('/api/ledger/journal?date_from='))).toBe(true);
    expect(screen.getByText(/1000 Cash/)).toBeInTheDocument();
  });

  it('shows the chart of accounts without date filters', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Chart of accounts' }));
    expect(await screen.findByText('4000')).toBeInTheDocument();
    expect(screen.queryByText('From')).not.toBeInTheDocument();
  });

  it('refuses a reversed date range without calling the server', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2000-01-01' } });
    expect(await screen.findByText('The start date is after the end date.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('shows the balance sheet with equity, a balanced flag and the no-opening note', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    expect(await screen.findByText('Total equity')).toBeInTheDocument();
    expect(screen.getByText(/No opening balances yet/)).toBeInTheDocument();
    expect(screen.getByText('Balanced')).toBeInTheDocument();
  });

  it('shows the ledger against supplier and customer records on the balance sheet', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    expect(await screen.findByText('Ledger against the records')).toBeInTheDocument();
    expect(screen.getAllByText('Matches').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Difference/)).toBeInTheDocument();
  });

  it('prints the shelf, the books and the difference on the stock line, even inside the tolerance', async () => {
    setup(TB, JOURNAL, null, { ...BS, stock_reconciliation: { as_of: '2026-11-30', account: '1200', ledger_value: 141294, shelf_value: 141294.31, difference: 0.31, tolerance: 1, agrees: true } });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    const card = await screen.findByTestId('stock-reconciliation');
    expect(card.textContent).toMatch(/141,294\.31/);
    expect(card.textContent).toMatch(/141,294\.00/);
    expect(card.textContent).toMatch(/0\.31/);
    expect(screen.queryByTestId('sheet-warning-inventory_negative')).toBeNull();
  });

  it('shows the stock warning the API sends, with the figures in the message', async () => {
    setup(TB, JOURNAL, null, {
      ...BS,
      stock_reconciliation: { as_of: '2026-11-30', account: '1200', ledger_value: -10768, shelf_value: 136990, difference: 147758, tolerance: 1, agrees: false },
      warnings: [{ code: 'inventory_negative', severity: 'error', message_en: 'The stock line reads -10,768.00 EGP while the records say the shelf is worth 136,990.00 EGP.', message_ar: 'سطر المخزون بالسالب.' }],
    });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    const alert = await screen.findByTestId('sheet-warning-inventory_negative');
    expect(alert).toHaveAttribute('role', 'alert');
    expect(alert.textContent).toMatch(/-10,768\.00/);
    const card = await screen.findByTestId('stock-reconciliation');
    expect(card.textContent).toMatch(/147,758\.00/);
  });

  it('reconciles the insurers against the company share still owed on the claims', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    expect(await screen.findByText('Insurers owe')).toBeInTheDocument();
    expect(screen.getByText(/Records: .*240/)).toBeInTheDocument();
    expect(screen.getAllByText('Matches').length).toBe(2);
  });

  it('sends the insurance receivables opening balance with the other amounts', async () => {
    const puts: any[] = [];
    setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => { if (init?.method === 'PUT') { puts.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); } return inner(url, init); });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    fireEvent.change(await screen.findByLabelText('Owed by insurers and companies'), { target: { value: '180' } });
    fireEvent.submit(screen.getByLabelText('Owed by insurers and companies').closest('form')!);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ insurance_receivables: 180, receivables: 0 });
  });

  it('sends the receivables opening balance with the other amounts', async () => {
    const puts: any[] = [];
    const calls = setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => { if (init?.method === 'PUT') { puts.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); } return inner(url, init); });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    fireEvent.change(await screen.findByLabelText('Owed by customers'), { target: { value: '75' } });
    fireEvent.submit(screen.getByLabelText('Owed by customers').closest('form')!);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ receivables: 75, payables: 0 });
    expect(calls.length).toBeGreaterThan(0);
  });

  it('saves opening balances with a PUT and refuses a negative amount', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    const cash = await screen.findByLabelText('Cash in drawer and safe');
    fireEvent.change(cash, { target: { value: '-5' } });
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText('Amounts must be zero or more.')).toBeInTheDocument();
    fireEvent.change(cash, { target: { value: '250' } });
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText(/Opening balances saved/)).toBeInTheDocument();
    expect(calls.filter((c) => c.includes('/opening-balances')).length).toBeGreaterThan(1);
  });

  it('lists closed months and reopens one only with a reason', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Month close' }));
    expect(await screen.findByText('October 2026')).toBeInTheDocument();
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('  ');
    await userEvent.click(screen.getByRole('button', { name: 'Reopen' }));
    expect(await screen.findByText('Give a reason for reopening the month.')).toBeInTheDocument();
    prompt.mockRestore();
  });

  it('shows the cash-flow tab with inflow, outflow, net change and closing cash', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Cash flow' }));
    expect(await screen.findByText('Net change')).toBeInTheDocument();
    expect(screen.getByText('Closing cash and bank')).toBeInTheDocument();
    expect(screen.getByText(/opening cash starts from zero/)).toBeInTheDocument();
    expect(calls.some((u) => u.includes('/api/ledger/cash-flow?'))).toBe(true);
  });

  it('labels the opening and delivery-collection sources instead of showing raw keys', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Cash flow' }));
    expect(await screen.findByText('Delivery collections')).toBeInTheDocument();
    expect(screen.getByText('Opening balances', { selector: 'td' })).toBeInTheDocument();
    expect(screen.queryByText('delivery_remittances')).toBeNull();
    expect(screen.queryByText('opening')).toBeNull();
  });

  it('does not call the server with an empty date and asks for one', async () => {
    const calls = setup();
    await screen.findByText('Cash');
    const n = calls.length;
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '' } });
    expect(await screen.findByText('Pick a date to load this view.')).toBeInTheDocument();
    expect(calls.length).toBe(n);
  });

  it('drops the save message when the user moves to another tab', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    const cash = await screen.findByLabelText('Cash in drawer and safe');
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText(/Opening balances saved/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Journal' }));
    await screen.findByText(/Sales \(cash\) x3/);
    expect(screen.queryByText(/Opening balances saved/)).toBeNull();
  });

  it('says the balance sheet is shop-wide when a branch is selected, and only then', async () => {
    const Pick: React.FC = () => { const { setSelectedBranchId } = useApp(); return <button type="button" onClick={() => setSelectedBranchId(2)}>pick-branch</button>; };
    setup(TB, JOURNAL, <Pick />);
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Balance sheet' }));
    await screen.findByText('Total equity');
    expect(screen.queryByRole('note')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'pick-branch' }));
    expect(await screen.findByRole('note')).toHaveTextContent(/whole shop/);
  });

  it('confirms a reopened month', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Month close' }));
    await screen.findByText('October 2026');
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('posted in error');
    await userEvent.click(screen.getByRole('button', { name: 'Reopen' }));
    expect(await screen.findByText('Month October 2026 reopened.')).toBeInTheDocument();
    prompt.mockRestore();
  });

  it('confirms a closed month', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Month close' }));
    await screen.findByText('October 2026');
    const prompt = vi.spyOn(window, 'prompt').mockReturnValue('');
    await userEvent.click(screen.getByRole('button', { name: /^Close \w+ \d{4}$/ }));
    expect(await screen.findByText(/^Month \w+ \d{4} closed\.$/)).toBeInTheDocument();
    prompt.mockRestore();
  });

  it('end-aligns the debit and credit columns of a journal entry', async () => {
    setup();
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Journal' }));
    const row = (await screen.findByText(/1000 Cash/)).closest('tr')!;
    const cells = Array.from(row.querySelectorAll('td'));
    expect(cells[1].className).toContain('text-end');
    expect(cells[2].className).toContain('text-end');
  });

  it('shows the journal date localized in the Arabic UI', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await screen.findByText('الخزنة');
    await userEvent.click(screen.getByRole('tab', { name: 'قيود اليومية' }));
    const memo = await screen.findByText(/مبيعات \(كاش\) ×3/);
    const card = memo.closest('div.rounded-2xl')!;
    expect(card.textContent).not.toContain('2026-11-02');
    expect(card.textContent).toContain('٠٢');
  });

  it('shows a closed month as a named Arabic month', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await screen.findByText('الخزنة');
    await userEvent.click(screen.getByRole('tab', { name: 'قفل الشهور' }));
    expect(await screen.findByText(/أكتوبر ٢٠٢٦/)).toBeInTheDocument();
    expect(screen.queryByText('2026-10')).toBeNull();
  });

  it('accepts Arabic-Indic digits in the opening balances and refuses unparseable text', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const bodies: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/ledger/opening-balances') && init?.method === 'PUT') { bodies.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); }
      if (url.includes('/api/ledger/opening-balances')) return Promise.resolve(json(200, { recorded: false }));
      if (url.includes('/api/ledger/stock-value')) return Promise.resolve(json(200, { as_of: '2026-11-30', stock_value: 0, batch_rows: 3, has_records: true, unvalued_batches: 0, comparable: true }));
      if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(200, TB));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><LedgerPage /></AppProvider>);
    await userEvent.click(await screen.findByRole('tab', { name: 'الأرصدة الافتتاحية' }));
    const cash = await screen.findByLabelText('النقدية');
    fireEvent.change(cash, { target: { value: 'ابجد' } });
    fireEvent.submit(cash.closest('form')!);
    expect(await screen.findByText('المبالغ لازم تكون صفر أو أكتر.')).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
    fireEvent.change(cash, { target: { value: '٥٠٠٫٢٥' } });
    fireEvent.submit(cash.closest('form')!);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ cash: 500.25, bank: 0 });
    expect(await screen.findByText(/تم حفظ الأرصدة الافتتاحية/)).toBeInTheDocument();
  });
});

describe('translateMemo', () => {
  it('leaves memos untouched in English', () => {
    expect(translateMemo('Sales (cash) x3', 'en')).toBe('Sales (cash) x3');
  });

  it('translates every journal memo shape into Arabic', () => {
    expect(translateMemo('Sales (cash) x3', 'ar')).toBe('مبيعات (كاش) ×3');
    expect(translateMemo('Refunds (instapay) x2', 'ar')).toBe('مرتجعات (إنستاباي) ×2');
    expect(translateMemo('Opening balances', 'ar')).toBe('الأرصدة الافتتاحية');
    expect(translateMemo('Driver remittance #7', 'ar')).toBe('تحصيل مندوب #7');
    expect(translateMemo('Goods received PO-9', 'ar')).toBe('استلام بضاعة PO-9');
    expect(translateMemo('Supplier payment #4', 'ar')).toBe('دفعة مورد #4');
    expect(translateMemo('Credit note CN-2', 'ar')).toBe('إشعار دائن CN-2');
    expect(translateMemo('Customer payment #5', 'ar')).toBe('دفعة عميل #5');
    expect(translateMemo('Company settlement #6', 'ar')).toBe('تسوية شركة تأمين #6');
    expect(translateMemo('Expense #8 rent', 'ar')).toBe('مصروف #8 إيجار');
    expect(translateMemo('Shift #3 drawer shortage', 'ar')).toBe('شفت #3 عجز الدرج');
    expect(translateMemo('Shift #3 drawer overage', 'ar')).toBe('شفت #3 زيادة الدرج');
  });

  it('keeps unknown memo text and unknown methods as-is', () => {
    expect(translateMemo('Something else entirely', 'ar')).toBe('Something else entirely');
    expect(translateMemo('Sales (vodafone) x1', 'ar')).toBe('مبيعات (vodafone) ×1');
  });

  it('renders the journal memo in Arabic when the UI is Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await userEvent.click(await screen.findByRole('tab', { name: 'قيود اليومية' }));
    expect(await screen.findByText('مبيعات (كاش) ×3')).toBeInTheDocument();
    expect(screen.queryByText('Sales (cash) x3')).toBeNull();
  });

  it('shows what the item records say beside the figure the owner types (#1720)', async () => {
    // information only: the figure stays the owner's, and the records are shown next to it, with the difference named
    const bodies: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/ledger/opening-balances') && init?.method === 'PUT') { bodies.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); }
      if (url.includes('/api/ledger/opening-balances')) return Promise.resolve(json(200, { recorded: false }));
      if (url.includes('/api/ledger/stock-value')) return Promise.resolve(json(200, { as_of: '2026-11-30', stock_value: 2400, batch_rows: 3, has_records: true, unvalued_batches: 0, comparable: true }));
      if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(200, TB));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><LedgerPage /></AppProvider>);
    await userEvent.click(await screen.findByRole('tab', { name: 'Opening balances' }));
    const field = await screen.findByLabelText('Stock value at cost') as HTMLInputElement;
    expect(field.readOnly).toBe(false);
    await waitFor(() => expect(screen.getByText(/The item records say/)).toBeInTheDocument());
    fireEvent.change(field, { target: { value: '2000' } });
    expect(field.value).toBe('2000');
    // the difference is named before the save, not after it
    expect(await screen.findByText(/a difference of/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Save opening balances' }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    // the owner's figure is what gets written to 1200, exactly as before this change
    expect(bodies[0].inventory).toBe(2000);
  });

  it('says there are no item records yet instead of showing a shelf of zero (#1720)', async () => {
    setup();
    const f = (globalThis as any).fetch as ReturnType<typeof vi.fn>;
    const inner = f.getMockImplementation()!;
    f.mockImplementation((url: string, init?: any) => {
      if (url.includes('/api/ledger/stock-value')) return Promise.resolve(json(200, { as_of: '2026-11-30', stock_value: 0, batch_rows: 0, has_records: false, unvalued_batches: 0, comparable: true }));
      return inner(url, init);
    });
    await screen.findByText('Cash');
    await userEvent.click(screen.getByRole('tab', { name: 'Opening balances' }));
    await screen.findByLabelText('Stock value at cost');
    expect(await screen.findByText(/No item records exist for/)).toBeInTheDocument();
    expect(screen.queryByText(/The item records say/)).toBeNull();
    expect(screen.queryByText(/a difference of/)).toBeNull();
  });

  it('still saves the owner\'s figure when the item records cannot be read (#1720)', async () => {
    // the records are information: a read that fails must not stand between the owner and a save that worked yesterday
    const bodies: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/ledger/opening-balances') && init?.method === 'PUT') { bodies.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); }
      if (url.includes('/api/ledger/opening-balances')) return Promise.resolve(json(200, { recorded: false }));
      if (url.includes('/api/ledger/stock-value')) return Promise.reject(new Error('nope'));
      if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(200, TB));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><LedgerPage /></AppProvider>);
    await userEvent.click(await screen.findByRole('tab', { name: 'Opening balances' }));
    const field = await screen.findByLabelText('Stock value at cost') as HTMLInputElement;
    expect(await screen.findByText(/The item records could not be read/)).toBeInTheDocument();
    fireEvent.change(field, { target: { value: '2000' } });
    await userEvent.click(screen.getByRole('button', { name: 'Save opening balances' }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].inventory).toBe(2000);
  });
  it('shows no comparison at all for a past date, and still saves the owner\'s figure (#1720)', async () => {
    // the rows carry today's quantities: a past date's figure would be today's shelf under an old date, so the screen
    // offers no number and no difference, and the save is untouched
    const bodies: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/ledger/opening-balances') && init?.method === 'PUT') { bodies.push(JSON.parse(init.body)); return Promise.resolve(json(200, { recorded: true })); }
      if (url.includes('/api/ledger/opening-balances')) return Promise.resolve(json(200, { recorded: false }));
      if (url.includes('/api/ledger/stock-value')) return Promise.resolve(json(200, { as_of: '2026-11-01', stock_value: 4000, batch_rows: 50, has_records: true, unvalued_batches: 0, comparable: false }));
      if (url.includes('/api/ledger/trial-balance')) return Promise.resolve(json(200, TB));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><LedgerPage /></AppProvider>);
    await userEvent.click(await screen.findByRole('tab', { name: 'Opening balances' }));
    const field = await screen.findByLabelText('Stock value at cost') as HTMLInputElement;
    await waitFor(() => expect(screen.getByText(/only compared on today/)).toBeInTheDocument());
    expect(screen.queryByText(/The item records say/)).toBeNull();
    expect(screen.queryByText(/a difference of/)).toBeNull();
    fireEvent.change(field, { target: { value: '2000' } });
    await userEvent.click(screen.getByRole('button', { name: 'Save opening balances' }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0].inventory).toBe(2000);
  });
});
