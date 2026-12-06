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

const saleOn = (id: number, paymentMethod: string) => ({
  id, invoice_number: `INV-2026-00${id}`, total_amount: 68, amount_paid: 68, payment_method: paymentMethod,
  created_at: '2026-12-06T09:00:00Z',
  items: [{ id: 7, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', quantity: 1, returned_quantity: 0, unit: 'box', line_total: 68 }],
} as unknown as SaleRecord);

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
};

// #1505: net_to_customer is what goes back, not cash. The dialog has to name the rail the server says it goes on,
// or the cashier opens the drawer on a refund the card is already carrying.
describe('POSReturnModal names the refund rail', () => {
  it('sends a card refund back to the card and never calls it cash', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    stubPreview({ sale_id: 41, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68, refund_method: 'card', rails: null });
    view(saleOn(41, 'card'));
    await typeQty('1');

    const line = await screen.findByTestId('preview-rail');
    expect(line.textContent).toContain('يرجع على الفيزا');
    expect(line.textContent).not.toMatch(/كاش/);
    expect(screen.getByTestId('preview-net')).toBeInTheDocument();
  });

  it('says cash only when the cash rail carries the money', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    stubPreview({ sale_id: 43, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68, refund_method: 'cash', rails: null });
    view(saleOn(43, 'cash'));
    await typeQty('1');

    const line = await screen.findByTestId('preview-rail');
    expect(line.textContent).toContain('Cash to customer');
    expect(line.textContent).toContain('68.00');
  });

  it('shows each rail of a split tender, not one unlabelled figure', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    stubPreview({ sale_id: 44, refund_amount: 92, company_part: 0, debt_part: 0, net_to_customer: 92, refund_method: 'card', rails: { cash: 40, card: 52 } });
    view(saleOn(44, 'cash'));
    await typeQty('1');

    await waitFor(() => expect(screen.getByTestId('preview-rail-cash').textContent).toContain('40.00'));
    expect(screen.getByTestId('preview-rail-card').textContent).toContain('52.00');
    // the single unlabelled line is gone: it would have said all 92.00 was one rail
    expect(screen.queryByTestId('preview-net')).toBeNull();
    expect(screen.queryByTestId('preview-rail')).toBeNull();
  });

  it('claims no rail at all when the server sends neither', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    stubPreview({ sale_id: 45, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68 });
    view(saleOn(45, 'card'));
    await typeQty('1');

    const line = await screen.findByTestId('preview-rail');
    expect(line.textContent).toContain('Back to the customer');
    expect(line.textContent).not.toMatch(/cash/i);
  });
});
