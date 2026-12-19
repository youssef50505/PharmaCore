import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomerAccountModal } from '@/modules/customers/components/CustomerAccountModal';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 2, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const ST = { opening_balance: 0, lines: [{ date: '2026-11-10T10:00:00', type: 'sale', reference: 'INV-3', description: '', debit: 300, credit: 0, balance: 300 }, { date: '2026-11-12T10:00:00', type: 'payment', reference: 'PAY-1', description: '', debit: 0, credit: 100, balance: 200 }], closing_balance: 200, current_debt_balance: 250, unreconciled: 50 };

function setup(st: any = ST) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (init?.method === 'POST') { posts.push({ url, body: JSON.parse(init.body) }); return Promise.resolve(json(200, {})); }
    if (url.includes('/statement')) return Promise.resolve(json(200, st));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomerAccountModal customer={{ id: 4, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
  return posts;
}

describe('CustomerAccountModal', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('shows the statement and the unexplained part of the debt', async () => {
    setup();
    expect(await screen.findByText('INV-3')).toBeInTheDocument();
    expect(screen.getByText('PAY-1')).toBeInTheDocument();
    expect(screen.getByText(/not explained by the movements/)).toBeInTheDocument();
  });

  it('names a first-day opening balance on the statement', async () => {
    setup({ ...ST, opening_balance: 250, lines: [{ date: '2026-11-01T00:00:00', type: 'opening', reference: 'OPENING', description: 'Opening balance', debit: 250, credit: 0, balance: 250 }], closing_balance: 250, current_debt_balance: 250, unreconciled: 0 });
    // the reference cell names the opening line in the reader's language, not with the machine token
    // the reference cell names the opening line in the reader's language (the card above says Opening too)
    expect((await screen.findAllByText('Opening')).length).toBeGreaterThan(1);
    expect(screen.getByText('Opening balance')).toBeInTheDocument();
  });

  it('takes a payment with the branch and an idempotency key, and refuses more than the debt', async () => {
    const posts = setup();
    await screen.findByText('INV-3');
    const amount = screen.getByLabelText('Amount received');
    fireEvent.change(amount, { target: { value: '999' } });
    await userEvent.click(screen.getByRole('button', { name: 'Take payment' }));
    expect(posts).toHaveLength(0);
    fireEvent.change(amount, { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Take payment' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toContain('/api/customers/4/payments');
    expect(posts[0].body).toMatchObject({ amount: 100, method: 'cash', branch_id: 2 });
    expect(String(posts[0].body.idempotency_key).length).toBeGreaterThan(8);
  });

  it('a 422 says the payment is recorded already, and the button waits instead of paying twice', async () => {
    // the sentence the pharmacist reads is the server's Arabic
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (init?.method === 'POST') return Promise.resolve(json(422, { code: 'idempotency_key_reused', detail: 'idempotency_key_reused', detail_ar: 'الفاتورة دي اتسجلت خلاص.' }));
      if (url.includes('/statement')) return Promise.resolve(json(200, ST));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><CustomerAccountModal customer={{ id: 4, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
    await screen.findByText('INV-3');
    fireEvent.change(screen.getByLabelText(/Amount received|المبلغ المستلم/), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: /Take payment|استلام دفعة/ }));
    const banner = await screen.findByTestId('idempotency-banner');
    expect(banner).toHaveAttribute('data-kind', 'recorded');
    expect(banner).toHaveTextContent('الفاتورة دي اتسجلت خلاص');
    expect(screen.getByRole('button', { name: /Take payment|استلام دفعة/ })).toBeDisabled();
  });

  it('accepts Arabic-Indic digits in the payment amount', async () => {
    const posts = setup();
    await screen.findByText('INV-3');
    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '٥٠' } });
    await userEvent.click(screen.getByRole('button', { name: 'Take payment' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.amount).toBe(50);
  });

  it('prints the statement as its own document, and never prints the page it sits on', async () => {
    setup();
    await screen.findByText('INV-3');
    await userEvent.click(screen.getByTestId('print-statement'));
    const sheet = await screen.findByTestId('statement-print');
    expect(sheet.textContent).toContain('Customer statement of account');
    expect(sheet.textContent).toContain('Mona');
    expect(sheet.textContent).toContain('INV-3');
    expect(sheet.textContent).toContain('PAY-1');
    // the sheet ends on the amount due (the same words the PDF uses), with the unexplained part as a bridge row
    expect(sheet.textContent).toContain('Balance due');
    expect(sheet.textContent).toContain('Customer signature');
    // the pay form must not be part of the print sheet
    expect(sheet.querySelector('form')).toBeNull();
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    await userEvent.click(screen.getByRole('button', { name: 'Print' }));
    // the page the pharmacist is looking at is not what goes to the printer
    expect(printSpy).not.toHaveBeenCalled();
    const frame = document.querySelector('iframe[data-print-document]') as HTMLIFrameElement | null;
    expect(frame).not.toBeNull();
    const printedDoc = frame?.contentDocument?.documentElement.outerHTML || '';
    expect(printedDoc).toContain('Customer statement of account');
    expect(printedDoc).toContain('INV-3');
    expect(printedDoc).not.toContain('Take payment');
    printSpy.mockRestore();
    frame?.remove();
    await userEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.queryByTestId('statement-print')).toBeNull();
    expect(screen.getByText('PAY-1')).toBeInTheDocument();
  });

  it('prints right-to-left in the Arabic UI', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await screen.findByText('INV-3');
    await userEvent.click(screen.getByTestId('print-statement'));
    const sheet = await screen.findByTestId('statement-print');
    expect(sheet.getAttribute('dir')).toBe('rtl');
    expect(sheet.textContent).toContain('كشف حساب عميل');
  });
});

describe('CustomerAccountModal credit limit', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  function setupLimit(role: string) {
    const puts: any[] = [];
    const u = { ...USER, role };
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, u));
      if (init?.method === 'PUT') { puts.push({ url, body: JSON.parse(init.body) }); return Promise.resolve(json(200, { etag: '"x"' })); }
      if (url.includes('/statement')) return Promise.resolve(json(200, ST));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><CustomerAccountModal customer={{ id: 4, name_en: 'Mona', credit_limit: 500 }} onClose={() => {}} /></AppProvider>);
    return puts;
  }

  it('owner sees the limit form and saves a number', async () => {
    const puts = setupLimit('admin');
    const input = await screen.findByLabelText(/Credit limit/);
    expect((input as HTMLInputElement).value).toBe('500');
    fireEvent.change(input, { target: { value: '750' } });
    await userEvent.click(screen.getByRole('button', { name: 'Save limit' }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0].url).toContain('/api/customers/4');
    expect(puts[0].body).toEqual({ credit_limit: 750 });
  });

  it('empty input clears the limit to null (unlimited)', async () => {
    const puts = setupLimit('admin');
    const input = await screen.findByLabelText(/Credit limit/);
    fireEvent.change(input, { target: { value: '' } });
    await userEvent.click(screen.getByRole('button', { name: 'Save limit' }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0].body).toEqual({ credit_limit: null });
  });

  it('pharmacist does not see the limit form', async () => {
    setupLimit('pharmacist');
    await screen.findByText('INV-3');
    expect(screen.queryByLabelText(/Credit limit/)).not.toBeInTheDocument();
  });
});
