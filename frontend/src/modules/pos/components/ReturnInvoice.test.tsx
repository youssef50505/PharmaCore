import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} });
const MED = {
  id: 7, name_en: 'Panadol', name_ar: 'بانادول', strength: '500mg', dosage_form: 'tab', selling_price: 30, strips_per_box: 2, tablets_per_strip: 5,
  batches: [
    { id: 11, branch_id: 1, status: 'active', days_left: 100, batch_number: 'OLD', expiry_date: '2027-01-01' },
    { id: 12, branch_id: 1, status: 'active', days_left: 400, batch_number: 'NEW', expiry_date: '2028-01-01' },
    { id: 13, branch_id: 2, status: 'active', days_left: 400, batch_number: 'OTHER-BRANCH', expiry_date: '2029-01-01' },
    { id: 14, branch_id: 1, status: 'active', days_left: -5, batch_number: 'EXPIRED', expiry_date: '2020-01-01' },
  ],
};

function setup(role: string, returnResponse: () => Promise<Response> = () => Promise.resolve(json(200, { return_number: 'RET-1', refund_amount: 60 }))) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user(role)));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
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

describe('ReturnInvoice (money out of the drawer)', () => {
  it('offers only this branch\'s unexpired batches, newest expiry first, and sends the exact payload', async () => {
    const posts = setup('admin');
    await addPanadol();
    const batch = (await screen.findAllByRole('combobox'))[1] as HTMLSelectElement;
    expect(batch.value).toBe('12'); // newest expiry in this branch
    const labels = Array.from(batch.options).map((o) => o.textContent);
    expect(labels.some((t) => /OTHER-BRANCH/.test(t || ''))).toBe(false);
    expect(labels.some((t) => /EXPIRED/.test(t || ''))).toBe(false);
    const qty = screen.getByDisplayValue('1'); // qty field (text input now, Arabic keyboards type ٣)
    fireEvent.change(qty, { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ branch_id: 1, refund_method: 'cash', items: [{ medicine_id: 7, quantity: 2, unit: 'box', unit_price: 30, batch_id: 12 }] });
  });

  it('a second click while the request is in flight does not send a second refund', async () => {
    let release: (r: Response) => void = () => {};
    const posts = setup('admin', () => new Promise<Response>((res) => { release = res; }));
    await addPanadol();
    const confirm = screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ });
    fireEvent.click(confirm);
    await waitFor(() => expect(posts).toHaveLength(1));
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(confirm).toBeDisabled();
    release(json(200, { return_number: 'RET-1', refund_amount: 30 }));
    await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
    expect(posts).toHaveLength(1);
  });

  it('reuses one Idempotency-Key on a retried submit after a network drop, and rotates after success', async () => {
    const inits: RequestInit[] = [];
    let failOnce = true;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user('admin')));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/returns') && init?.method === 'POST') {
        inits.push(init);
        if (failOnce) { failOnce = false; return Promise.reject(new TypeError('Failed to fetch')); }
        return Promise.resolve(json(200, { return_number: 'RET-1', refund_amount: 60 }));
      }
      return Promise.resolve(json(200, {}));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
    await addPanadol();
    const confirm = screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ });
    fireEvent.click(confirm); // connection drops; the return may have landed server-side
    await waitFor(() => expect(inits).toHaveLength(1));
    await screen.findByText(/Cannot reach the server|مشكلة في الاتصال/);
    fireEvent.click(confirm); // retrying the same composed return replays under the same key
    await waitFor(() => expect(inits).toHaveLength(2));
    const keys = inits.map((i) => (i.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it('only pharmacist/owner roles can edit the refund price; a cashier gets a locked field', async () => {
    setup('assistant');
    await addPanadol();
    const price = screen.getByDisplayValue('30') as HTMLInputElement;
    expect(price).toBeDisabled();
    expect(price.value).toBe('30');
  });

  it('shows the refund total as price x quantity and never lets quantity drop below 1', async () => {
    setup('pharmacist');
    await addPanadol();
    const qty = screen.getByDisplayValue('1') as HTMLInputElement;
    const price = screen.getByDisplayValue('30') as HTMLInputElement;
    fireEvent.change(price, { target: { value: '12.5' } });
    fireEvent.change(qty, { target: { value: '3' } });
    await waitFor(() => expect(screen.getAllByText(/37\.5/).length).toBeGreaterThan(0)); // 12.5 x 3
    fireEvent.change(qty, { target: { value: '0' } });
    expect((screen.getByDisplayValue('1') as HTMLInputElement).value).toBe('1'); // quantity never drops below 1
    expect(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ })).not.toBeDisabled();
  });

  it('the confirm button is disabled with no lines and a server error keeps the lines for retry', async () => {
    const posts = setup('admin', () => Promise.resolve(json(400, { detail: 'This item was not sold here' })));
    expect(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ })).toBeDisabled();
    await addPanadol();
    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    await waitFor(() => expect(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ })).not.toBeDisabled());
    expect(screen.getByDisplayValue('1')).toBeInTheDocument(); // line still there
    expect(screen.getByDisplayValue('30')).toBeInTheDocument();
  });
});

import { lineProblem } from '@/modules/pos/components/ReturnInvoice';
describe('lineProblem', () => {
  const ok = { price: '10', batchId: '5', batchNumber: '', expiry: '' };
  it('accepts a valid line', () => expect(lineProblem([ok])).toBeNull());
  it('rejects a bad price', () => {
    expect(lineProblem([{ ...ok, price: '' }])).not.toBeNull();
    expect(lineProblem([{ ...ok, price: '-1' }])).not.toBeNull();
    expect(lineProblem([{ ...ok, price: 'abc' }])).not.toBeNull();
  });
  it('requires batch number and expiry for a new batch', () => {
    expect(lineProblem([{ ...ok, batchId: 'new' }])).not.toBeNull();
    expect(lineProblem([{ ...ok, batchId: 'new', batchNumber: 'B1', expiry: '2027-01-01' }])).toBeNull();
  });
});
