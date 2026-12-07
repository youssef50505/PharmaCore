import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} });
const MED = {
  id: 7, name_en: 'Panadol', name_ar: 'بانادول', strength: '500mg', dosage_form: 'tab', selling_price: 30, strips_per_box: 1, tablets_per_strip: 1,
  batches: [{ id: 11, branch_id: 1, status: 'active', days_left: 100, batch_number: 'OLD', expiry_date: '2027-01-01' }],
};
const CUST = { id: 5, code: 'C-5', name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550101', debt_balance: 500, credit_limit: null };

function setup(customers: any[], returnResponse: () => Promise<Response>) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user('pharmacist')));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, customers));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/returns') && init?.method === 'POST') { posts.push(JSON.parse(String(init.body))); return returnResponse(); }
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
  return posts;
}

async function addPanadol() {
  fireEvent.change(screen.getByPlaceholderText(/Search by name|ابحث بالاسم/), { target: { value: 'pana' } });
  fireEvent.click(await screen.findByRole('button', { name: /Panadol|بانادول/ }));
}

async function pickCustomer(name = 'Mona') {
  fireEvent.change(screen.getByLabelText(/Customer|العميل/), { target: { value: name } });
  fireEvent.click(await screen.findByRole('button', { name: /Mona Adel|منى عادل/ }));
}

describe('ReturnInvoice names the customer (#1711)', () => {
  it('sends the customer with the return and shows the balance it settles before any cash leaves', async () => {
    const posts = setup([CUST], () => Promise.resolve(json(200, { return_number: 'RET-9', refund_amount: 30, debt_part: 30 })));
    await addPanadol();
    await pickCustomer();
    expect(screen.getByTestId('return-customer-balance').textContent).toMatch(/500/);
    // the whole 30.00 goes against the 500.00 balance: nothing comes out of the drawer
    expect(screen.getByTestId('return-settlement').textContent).toMatch(/0\.00|٠٫٠٠/);
    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ branch_id: 1, customer_id: 5, refund_method: 'cash' });
  });

  it('pays only what is left after the balance is settled', async () => {
    const posts = setup([{ ...CUST, debt_balance: 10 }], () => Promise.resolve(json(200, { return_number: 'RET-10', refund_amount: 60, debt_part: 10 })));
    await addPanadol();
    const qty = screen.getByDisplayValue('1');
    fireEvent.change(qty, { target: { value: '2' } });  // 2 x 30.00
    await pickCustomer();
    const settlement = screen.getByTestId('return-settlement').textContent || '';
    expect(settlement).toMatch(/10\.00|١٠٫٠٠/);   // settles the balance
    expect(settlement).toMatch(/50\.00|٥٠٫٠٠/);   // and the rest is cash
    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].customer_id).toBe(5);
  });

  it('a walk-in return sends no customer at all', async () => {
    const posts = setup([CUST], () => Promise.resolve(json(200, { return_number: 'RET-11', refund_amount: 30 })));
    await addPanadol();
    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].customer_id).toBeUndefined();
  });
});
