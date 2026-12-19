import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} });

// 2 strips of 12 tablets, 36.50 a box: one strip is 18.25
const MED = {
  id: 7, name_en: 'Panadol', name_ar: 'بانادول', strength: '500mg', dosage_form: 'tab', selling_price: 36.5,
  strips_per_box: 2, tablets_per_strip: 12,
  batches: [{ id: 11, branch_id: 1, status: 'active', days_left: 400, batch_number: 'B1', expiry_date: '2028-01-01' }],
};
// one strip per box is the box itself: the server refuses "strip" for it, so the screen must not offer it
const ONE_STRIP = { ...MED, id: 9, name_en: 'SingleStrip', name_ar: 'شريط واحد', selling_price: 20, strips_per_box: 1, tablets_per_strip: 10 };

function setup(meds: any[] = [MED]) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user('admin')));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, meds));
    if (url.includes('/api/returns') && init?.method === 'POST') {
      posts.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(200, { return_number: 'RET-1', refund_amount: 36.5 }));
    }
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
  return posts;
}

async function addFirst() {
  fireEvent.change(screen.getByPlaceholderText(/Search by name|ابحث بالاسم/), { target: { value: 'pana' } });
  fireEvent.click((await screen.findAllByRole('button', { name: /Panadol|بانادول|SingleStrip|شريط واحد/ }))[0]);
}

describe('the invoice-less return screen and strips', () => {
  it('hands back two strips of a box, priced at the strip, and the line multiplies out', async () => {
    const posts = setup();
    await addFirst();
    const unit = screen.getAllByRole('combobox')[0] as HTMLSelectElement;
    expect(Array.from(unit.options).map((o) => o.value)).toEqual(['box', 'strip', 'tablet']);
    fireEvent.change(unit, { target: { value: 'strip' } });
    // one strip of a 36.50 box is 18.25, kept exact so two strips make the box price
    const price = (await screen.findAllByDisplayValue('18.25'))[0] as HTMLInputElement;
    expect(price).toBeTruthy();
    const qty = screen.getByDisplayValue('1');
    fireEvent.change(qty, { target: { value: '2' } });
    expect(screen.getAllByText(/36[.,]50/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].items[0]).toMatchObject({ medicine_id: 7, quantity: 2, unit: 'strip', batch_id: 11 });
    // nobody typed a price, so the line carries none and the server derives the strip's own price
    expect(posts[0].items[0].unit_price).toBeUndefined();
  });

  it('does not offer a strip when a box holds one strip: that unit is the box and the server refuses it', async () => {
    setup([ONE_STRIP]);
    await addFirst();
    const unit = screen.getAllByRole('combobox')[0] as HTMLSelectElement;
    expect(Array.from(unit.options).map((o) => o.value)).toEqual(['box', 'tablet']);
  });
});
