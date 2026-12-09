import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { SaleRecord } from '@/shared/types';

const json = (status: number, body: any) =>
  Promise.resolve({
    ok: status < 400,
    status,
    headers: { get: (k: string) => (k.toLowerCase() === 'content-type' ? 'application/json' : null) },
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as unknown as Response);

const sale = (over: object) => ({
  id: 9, invoice_number: 'INV-2026-0009', total_amount: 92, amount_paid: 0, payment_method: 'credit',
  created_at: '2026-12-04T12:00:00Z',
  items: [{ id: 3, medicine_name_en: 'Antinal 200mg', medicine_name_ar: 'أنتينال 200 مجم', quantity: 2, returned_quantity: 0, unit: 'box', line_total: 92 }],
  ...over,
}) as unknown as SaleRecord;

const view = (s: SaleRecord) => render(<AppProvider><POSReturnModal sale={s} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);

/** The server's answer for a credit return (the owner's rule, pinned by backend tests/test_credit_paid_then_returned):
 *  the part of the bill the customer already paid comes back as cash, only the still-unpaid remainder cancels debt.
 *  The screen must show that split and nothing of its own. */
const stubSplit = (split: { refund_amount: number; debt_part: number; net_to_customer: number }) => {
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) {
      return json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' });
    }
    if (url.includes('/return-preview')) return json(200, { company_part: 0, ...split });
    return json(200, []);
  }));
};

const typeQty = async (n: string) => {
  const user = userEvent.setup();
  const q = screen.getByDisplayValue('0');
  await user.clear(q);
  await user.type(q, n);
  // the counter says what condition the goods came back in before anything can be confirmed (#2014)
  await user.selectOptions(screen.getByRole('combobox', { name: /Condition|حالة/ }), 'sellable');
};

describe('POSReturnModal on a credit sale', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); });

  it('says nothing leaves the drawer when nothing was paid', async () => {
    // half of a 92 bill, none of it paid: the server cancels the whole 46 as debt and pays no cash
    stubSplit({ refund_amount: 46, debt_part: 46, net_to_customer: 0 });
    view(sale({}));
    await typeQty('1');
    await waitFor(() => expect(screen.getByTestId('preview-debt')).toHaveTextContent('46.00'));
    expect(screen.getByTestId('preview-net')).toHaveTextContent('0.00');
  });

  it('gives back the paid part in cash and cancels only the rest', async () => {
    // the full 92: 40 was paid at the counter, 52 is still debt, so 40 leaves the drawer
    stubSplit({ refund_amount: 92, debt_part: 52, net_to_customer: 40 });
    view(sale({ amount_paid: 40 }));
    await typeQty('2');
    await waitFor(() => expect(screen.getByTestId('preview-debt')).toHaveTextContent('52.00'));
    expect(screen.getByTestId('preview-net')).toHaveTextContent('40.00');
    expect(screen.getByTestId('preview-refund')).toHaveTextContent('92.00');
  });
});
