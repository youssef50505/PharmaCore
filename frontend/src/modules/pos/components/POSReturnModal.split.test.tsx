import React from 'react';
import { describe, expect, it, vi } from 'vitest';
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

const INSURED = {
  id: 41, invoice_number: 'INV-2026-0041', total_amount: 92, amount_paid: 92, payment_method: 'cash',
  created_at: '2026-12-06T09:00:00Z',
  insurance: { company_name_en: 'Misr Health', company_name_ar: 'مصر للتأمين', member_no: 'M1', coverage_pct: 80, company_share: 73.6, customer_share: 18.4, outstanding: 73.6 },
  items: [{ id: 7, medicine_name_en: 'Antinal 200mg', medicine_name_ar: 'أنتينال 200 مجم', quantity: 2, returned_quantity: 0, unit: 'box', line_total: 92 }],
} as unknown as SaleRecord;

const CREDIT = {
  id: 42, invoice_number: 'INV-2026-0042', total_amount: 92, amount_paid: 0, payment_method: 'credit',
  created_at: '2026-12-06T09:00:00Z',
  items: [{ id: 8, medicine_name_en: 'Antinal 200mg', medicine_name_ar: 'أنتينال 200 مجم', quantity: 2, returned_quantity: 0, unit: 'box', line_total: 92 }],
} as unknown as SaleRecord;

const stubPreview = (preview: object) => {
  const calls: any[] = [];
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) {
      return json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' });
    }
    if (init?.method === 'POST' && url.includes('/return-preview')) {
      calls.push({ url, body: JSON.parse(String(init.body)) });
      return json(200, preview);
    }
    return json(200, []);
  }));
  return calls;
};

const view = (sale: SaleRecord) =>
  render(<AppProvider><POSReturnModal sale={sale} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);

const typeQty = async (n: string) => {
  const user = userEvent.setup();
  const q = screen.getByRole('textbox', { name: /Return quantity|كمية المرتجع/ });
  await user.clear(q);
  await user.type(q, n);
  // the counter says what condition the goods came back in before anything can be confirmed (#2014)
  await user.selectOptions(screen.getByRole('combobox', { name: /Condition|حالة/ }), 'sellable');
};

describe('POSReturnModal shows the split the return will record', () => {
  it('takes the insurer share off an insured refund instead of promising the customer the company money', async () => {
    const calls = stubPreview({ sale_id: 41, refund_amount: 92, company_part: 73.6, debt_part: 0, net_to_customer: 18.4, refund_method: 'cash', rails: null });
    view(INSURED);
    await typeQty('2');

    // the screen asks the server for the split of exactly these two boxes
    expect((await screen.findByTestId('preview-insurer')).textContent).toContain('73.60');
    expect(screen.getByTestId('preview-net')).toHaveTextContent('18.40');
    expect(screen.getByTestId('preview-refund')).toHaveTextContent('92.00');
    expect(calls).toHaveLength(1);
    expect(calls[0].body.items).toEqual([{ sale_item_id: 7, quantity: 2, unit: 'box' }]);
  });

  it('shows no split of its own and keeps confirm shut when the server never answers', async () => {
    // an 80% insured sale of 100.00: the screen's own arithmetic would print the whole 100.00 to the customer
    // where the server posts 34.00. With no server answer there is no figure to hand money out against.
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' });
      if (url.includes('/return-preview')) return Promise.reject(new TypeError('Failed to fetch'));
      return json(200, []);
    }));
    view(INSURED);
    await typeQty('2');

    expect(await screen.findByTestId('preview-unavailable')).toBeInTheDocument();
    expect(screen.queryByTestId('preview-net')).not.toBeInTheDocument();
    expect(screen.queryByTestId('preview-refund')).not.toBeInTheDocument();
    // what the screen can work out itself is labelled as an estimate, never as the refund
    expect(screen.getByTestId('preview-estimate')).toHaveTextContent(/Unconfirmed estimate/i);
    expect(screen.getByRole('button', { name: /Confirm return/i })).toBeDisabled();
  });

  it('drops the split it had when the quantity changes, instead of showing the old money', async () => {
    // the server answers per request: one box returns 46, two boxes 92
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' });
      if (url.includes('/return-preview')) {
        const qty = JSON.parse(String(init.body)).items[0].quantity;
        return json(200, { refund_amount: qty * 46, company_part: 0, debt_part: 0, net_to_customer: qty * 46 });
      }
      return json(200, []);
    }));
    view(CREDIT);
    await typeQty('1');
    await waitFor(() => expect(screen.getByTestId('preview-refund')).toHaveTextContent('46.00'));

    await typeQty('2');
    // the answer belongs to one box; the moment the quantity moves it is not this cart's money any more
    expect(screen.queryByTestId('preview-refund')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Confirm return/i })).toBeDisabled();
    await waitFor(() => expect(screen.getByTestId('preview-refund')).toHaveTextContent('92.00'));
    expect(screen.getByRole('button', { name: /Confirm return/i })).toBeEnabled();
  });

  it('shows the debt the customer already paid coming back as cash, not as debt cancelled', async () => {
    // half the debt was settled before he came back: the server cancels only the unpaid half
    stubPreview({ sale_id: 42, refund_amount: 92, company_part: 0, debt_part: 46, net_to_customer: 46, refund_method: 'credit', rails: null });
    view(CREDIT);
    await typeQty('2');

    // the fallback line the screen can work out itself says the whole 92 cancels debt; the server's answer replaces it
    await waitFor(() => expect(screen.getByTestId('preview-debt')).toHaveTextContent('46.00'));
    expect(screen.getByTestId('preview-net')).toHaveTextContent('46.00');
  });
});
