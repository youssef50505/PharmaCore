import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { SaleRecord } from '@/shared/types';

/**
 * A card refund is money going back on the card, not money leaving the drawer (#1505).
 *
 * The dialog printed "اللي بيطلع للعميل / Cash to customer" over a figure that is not a cash figure: on a card sale
 * the cashier read it, opened the drawer and handed over the refund the card had already returned.
 */

const json = (status: number, body: any) =>
  Promise.resolve({
    ok: status < 400,
    status,
    headers: { get: (k: string) => (k.toLowerCase() === 'content-type' ? 'application/json' : null) },
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as unknown as Response);

const CARD_SALE = {
  id: 51, invoice_number: 'INV-2026-0051', total_amount: 68, amount_paid: 68, payment_method: 'card',
  created_at: '2026-12-06T09:00:00Z',
  items: [{ id: 9, medicine_name_en: 'Antinal 200mg', medicine_name_ar: 'أنتينال 200 مجم', quantity: 1, returned_quantity: 0, unit: 'box', line_total: 68 }],
} as unknown as SaleRecord;

const stubPreview = (preview: object) => {
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) {
      return json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' });
    }
    if (url.includes('/return-preview')) return json(200, preview);
    return json(200, []);
  }));
};

const view = () =>
  render(<AppProvider><POSReturnModal sale={CARD_SALE} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);

const typeQty = async (n: string) => {
  const user = userEvent.setup();
  const q = screen.getByRole('textbox', { name: /Return quantity|كمية المرتجع/ });
  await user.clear(q);
  await user.type(q, n);
  // the counter says what condition the goods came back in before anything can be confirmed (#2014)
  await user.selectOptions(screen.getByRole('combobox', { name: /Condition|حالة/ }), 'sellable');
};

describe('a card refund names the card', () => {
  it('prints the rail the server recorded and never calls it cash', async () => {
    stubPreview({ sale_id: 51, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68, refund_method: 'card', rails: { card: 68 } });
    view();
    await typeQty('1');

    const rail = await screen.findByTestId('preview-rail-card');
    expect(rail).toHaveTextContent('68.00');
    expect(rail).toHaveTextContent(/الفيزا|card/i);
    // the defect: the dialog used to promise cash to the customer over a card refund
    expect(screen.queryByTestId('preview-rail-cash')).not.toBeInTheDocument();
    expect(screen.queryByText(/Cash to customer/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/كاش للعميل/)).not.toBeInTheDocument();
  });

  it('shows every rail when a return is split, so the cashier hands over only the cash part', async () => {
    stubPreview({ sale_id: 51, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68, refund_method: 'card', rails: { cash: 20, card: 48 } });
    view();
    await typeQty('1');

    await waitFor(() => expect(screen.getByTestId('preview-rail-cash')).toHaveTextContent('20.00'));
    expect(screen.getByTestId('preview-rail-card')).toHaveTextContent('48.00');
  });

  it('prints an unknown rail as stored rather than defaulting it to cash', async () => {
    stubPreview({ sale_id: 51, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68, refund_method: 'voucher', rails: { voucher: 68 } });
    view();
    await typeQty('1');

    const rail = await screen.findByTestId('preview-rail-voucher');
    expect(rail).toHaveTextContent('68.00');
    expect(screen.queryByText(/Cash to customer/i)).not.toBeInTheDocument();
  });
});
