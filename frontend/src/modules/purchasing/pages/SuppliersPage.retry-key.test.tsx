import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا', balance_due: 500 };
const PO = { id: 5, supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'pending', total_cost: 100, created_at: '2026-11-01T10:00:00', items: [{ id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit_cost: 10 }] };

// The network dies after the server saved the write: the first answer never arrives, so the screen shows an error
// and the person taps the button again. That second tap must carry the SAME Idempotency-Key, so the server replays
// the first answer instead of paying the supplier / receiving the goods twice.
function setup(failPath: string) {
  const writes: { url: string; headers: any; body: any }[] = [];
  let failed = false;
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (init?.method === 'POST' && url.includes(failPath)) {
      writes.push({ url, headers: init.headers, body: JSON.parse(init.body || '{}') });
      if (!failed) { failed = true; return Promise.reject(new TypeError('Failed to fetch')); }
      return Promise.resolve(json(200, { status: 'paid', new_balance_due: 0 }));
    }
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
    if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [SUPPLIER]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><SuppliersPage /></AppProvider>);
  return writes;
}
const keyOf = (w: { headers: any }) => String(new Headers(w.headers).get('Idempotency-Key'));

describe('SuppliersPage retry after a dropped connection', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('a 422 on a supplier payment says it is recorded already, and the confirm button waits', async () => {
    const user = userEvent.setup();
    const writes: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (init?.method === 'POST' && url.includes('/api/suppliers/payments')) {
        writes.push(url);
        return Promise.resolve(json(422, { code: 'idempotency_key_reused', detail: 'idempotency_key_reused', detail_ar: 'الفاتورة دي اتسجلت خلاص.' }));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
      if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [SUPPLIER]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /suppliers & payables/i }));
    await user.click(await screen.findByRole('button', { name: /record payment/i }));
    const amount = await screen.findByLabelText('Amount');
    await user.clear(amount);
    await user.type(amount, '250');
    await user.click(screen.getByRole('button', { name: /confirm payment/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(1));
    const banner = await screen.findByTestId('idempotency-banner');
    expect(banner).toHaveAttribute('data-kind', 'recorded');
    expect(screen.getByRole('button', { name: /confirm payment/i })).toBeDisabled();
  });

  it('a supplier payment tapped again after a network failure reuses the same Idempotency-Key', async () => {
    const user = userEvent.setup();
    const writes = setup('/api/suppliers/payments');
    await user.click(await screen.findByRole('button', { name: /suppliers & payables/i }));
    await user.click(await screen.findByRole('button', { name: /record payment/i }));
    const amount = await screen.findByLabelText('Amount');
    await user.clear(amount);
    await user.type(amount, '250');
    await user.click(screen.getByRole('button', { name: /confirm payment/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(1));
    await user.click(await screen.findByRole('button', { name: /confirm payment/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(2));
    expect(keyOf(writes[1])).toBe(keyOf(writes[0]));
  });

  it('a different payment amount after a failure gets a new key', async () => {
    const user = userEvent.setup();
    const writes = setup('/api/suppliers/payments');
    await user.click(await screen.findByRole('button', { name: /suppliers & payables/i }));
    await user.click(await screen.findByRole('button', { name: /record payment/i }));
    const amount = await screen.findByLabelText('Amount');
    await user.clear(amount);
    await user.type(amount, '250');
    await user.click(screen.getByRole('button', { name: /confirm payment/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(1));
    await user.clear(await screen.findByLabelText('Amount'));
    await user.type(screen.getByLabelText('Amount'), '300');
    await user.click(screen.getByRole('button', { name: /confirm payment/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(2));
    expect(keyOf(writes[1])).not.toBe(keyOf(writes[0]));
  });

  it('a partial receipt tapped again after a network failure reuses the same Idempotency-Key', async () => {
    const user = userEvent.setup();
    const writes = setup('/receive');
    await user.click(await screen.findByRole('button', { name: /receive/i }));
    const qty = await screen.findByLabelText('Quantity received');
    await user.clear(qty);
    await user.type(qty, '5');
    await user.type(screen.getByLabelText('Batch number'), 'LOT-1');  // never pre-filled (#1462)
    await user.type(screen.getByLabelText('Expiry date'), '2028-01-15');
    await user.click(screen.getByRole('button', { name: /confirm receipt/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(1));
    await user.click(await screen.findByRole('button', { name: /confirm receipt/i }));
    await vi.waitFor(() => expect(writes).toHaveLength(2));
    expect(keyOf(writes[1])).toBe(keyOf(writes[0]));
  });
});
