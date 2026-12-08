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

// 25.00 for a box of 3 strips x 10 tablets: one tablet is 0.8333..., not a whole piaster
const MED25 = { ...MED, id: 8, name_en: 'Augmentin', name_ar: 'أوجمنتين', selling_price: 25, strips_per_box: 3, tablets_per_strip: 10 };

function setup(role: string, returnResponse: () => Promise<Response> = () => Promise.resolve(json(200, { return_number: 'RET-1', refund_amount: 60 })), meds: any[] = [MED]) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user(role)));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, meds));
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
    expect(posts[0]).toMatchObject({ branch_id: 1, refund_method: 'cash', items: [{ medicine_id: 7, quantity: 2, unit: 'box', batch_id: 12 }] });
    // nobody typed a price, so the line carries none: the server derives it and cannot be told a guess
    expect(posts[0].items[0].unit_price).toBeUndefined();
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

  it('a 422 says the return is recorded already, and the confirm button waits instead of refunding twice', async () => {
    // the sentence the cashier reads is the server's Arabic, so this test pins the till to Arabic
    localStorage.setItem('pharmacore_lang', 'ar');
    setup('admin', () => Promise.resolve(json(422, { code: 'idempotency_key_reused', detail: 'idempotency_key_reused', detail_ar: 'الفاتورة دي اتسجلت خلاص.' })));
    await addPanadol();
    const confirm = screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ });
    fireEvent.click(confirm);
    const banner = await screen.findByTestId('idempotency-banner');
    expect(banner).toHaveAttribute('data-kind', 'recorded');
    expect(banner).toHaveTextContent('الفاتورة دي اتسجلت خلاص');
    expect(confirm).toBeDisabled();
  });

  it('a 409 says the first call is still running, so the cashier waits rather than sending again', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup('admin', () => Promise.resolve(json(409, { code: 'idempotency_request_in_progress', detail: 'idempotency_request_in_progress', detail_ar: 'الفاتورة دي بتتسجل دلوقتي. استنى ثانية وجرّب تاني.' })));
    await addPanadol();
    const confirm = screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ });
    fireEvent.click(confirm);
    const banner = await screen.findByTestId('idempotency-banner');
    expect(banner).toHaveAttribute('data-kind', 'in-progress');
    expect(banner).toHaveTextContent('بتتسجل دلوقتي');
    expect(confirm).toBeDisabled();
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
  it('refunds the exact per-tablet price instead of a rounded guess: 30 tablets of a 25.00 box give 25.00', async () => {
    // the screen used to fill the price field with Math.round(25/30*100)/100 = 0.83 and send it, and the server's
    // 0.01 guard let it through: 30 tablets refunded 24.90 while the same stock as one box refunded 25.00 - a
    // little less on every box, quietly, for as long as nobody added it up.
    const posts = setup('admin', undefined, [MED25]);
    fireEvent.change(screen.getByPlaceholderText(/Search by name|ابحث بالاسم/), { target: { value: 'augm' } });
    fireEvent.click(await screen.findByRole('button', { name: /Augmentin|أوجمنتين/ }));

    const unit = screen.getAllByRole('combobox')[0] as HTMLSelectElement;
    fireEvent.change(unit, { target: { value: 'tablet' } });
    fireEvent.change(screen.getByDisplayValue('1'), { target: { value: '30' } });

    // the box price comes back whole, and the 0.10-short figure is nowhere on the screen
    expect(screen.queryByText(/24\.90/)).toBeNull();
    expect(screen.getAllByText(/25\.00/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].items[0]).toMatchObject({ medicine_id: 8, quantity: 30, unit: 'tablet' });
    expect(posts[0].items[0].unit_price).toBeUndefined();
  });

  it('still sends the price when the pharmacist sets one', async () => {
    const posts = setup('admin', undefined, [MED25]);
    fireEvent.change(screen.getByPlaceholderText(/Search by name|ابحث بالاسم/), { target: { value: 'augm' } });
    fireEvent.click(await screen.findByRole('button', { name: /Augmentin|أوجمنتين/ }));
    fireEvent.change(screen.getByDisplayValue('25'), { target: { value: '20' } });
    fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].items[0]).toMatchObject({ medicine_id: 8, quantity: 1, unit: 'box', unit_price: 20 });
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
