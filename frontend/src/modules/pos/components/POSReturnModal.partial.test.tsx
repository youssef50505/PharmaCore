import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { json } from '@/test/helpers';
import { SaleRecord } from '@/shared/types';

// One box of 3 strips x 10 tablets = 30 tablets, paid 30.00, nothing returned yet.
const SALE = {
  id: 11, invoice_number: 'INV-2026-0011', total_amount: 30, created_at: '2026-12-05T09:00:00Z',
  items: [{
    id: 4, medicine_id: 10, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا',
    batch_number: 'B1', quantity: 1, unit: 'box', unit_price: 30, unit_cost: 20, line_total: 30,
    returned_quantity: 0, returned_tablets: 0, line_tablets: 30, tablets_per_box: 30, tablets_per_strip: 10,
  }],
} as unknown as SaleRecord;

const setup = () => render(<AppProvider><POSReturnModal sale={SALE} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);

describe('POSReturnModal on a box line (partial unit)', () => {
  it('offers box, strip and tablet for a line sold as a box', () => {
    setup();
    const group = screen.getByRole('group', { name: /Return unit|وحدة المرتجع/ });
    expect(within(group).getByRole('button', { name: /Box|علبة/ })).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: /Strip|شريط/ })).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: /Tablet|قرص/ })).toBeInTheDocument();
  });

  it('counts the strips the customer brings back and posts them in that unit', async () => {
    const posts: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' }));
      if (init?.method === 'POST' && url.includes('/returns')) {
        posts.push(JSON.parse(String(init.body)));
        return Promise.resolve(json(200, { id: 6, return_number: 'RET-00006', refund_amount: 20 }));
      }
      // two strips of a 30-tablet box at 30.00: the server's own split for the lines on screen
      if (url.includes('/return-preview')) return Promise.resolve(json(200, { refund_amount: 20, company_part: 0, debt_part: 0, net_to_customer: 20 }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    setup();
    const user = userEvent.setup();

    // the strip button is the way to hand back part of a box
    const group = screen.getByRole('group', { name: /Return unit|وحدة المرتجع/ });
    await user.click(within(group).getByRole('button', { name: /Strip|شريط/ }));

    const q = screen.getByRole('textbox', { name: /Return quantity|كمية المرتجع/ });
    await user.clear(q);
    await user.type(q, '2');
    await user.selectOptions(screen.getByRole('combobox', { name: /Condition|حالة/ }), 'sellable');
    // two strips is 20 of the 30 tablets: the whole box is 30.00, so 20.00 comes back
    // the server's split for the two strips arrives a beat after the quantity
    expect(await screen.findByTestId('preview-refund')).toHaveTextContent('20.00');

    await user.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    expect(posts).toHaveLength(1);
    expect(posts[0].items).toEqual([{ sale_item_id: 4, quantity: 2, unit: 'strip', condition: 'sellable' }]);
  });

  it('clamps to the tablets left in the chosen unit, not to the number of boxes', async () => {
    setup();
    const user = userEvent.setup();
    const group = screen.getByRole('group', { name: /Return unit|وحدة المرتجع/ });
    await user.click(within(group).getByRole('button', { name: /Tablet|قرص/ }));
    const q = screen.getByRole('textbox', { name: /Return quantity|كمية المرتجع/ });
    await user.clear(q);
    await user.type(q, '99');
    expect(q).toHaveValue('30'); // 30 tablets, not 1 box
  });

  it('shows what is left in tablets when part of the box already came back', () => {
    const partly = {
      ...SALE,
      items: [{ ...SALE.items[0], returned_quantity: 0.6667, returned_tablets: 20 }],
    } as unknown as SaleRecord;
    render(<AppProvider><POSReturnModal sale={partly} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);
    expect(screen.getByTestId('left-4')).toHaveTextContent(/10/);
  });
});
