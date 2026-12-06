import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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

const SALE = {
  id: 41, invoice_number: 'INV-2026-0041', total_amount: 68, amount_paid: 68, payment_method: 'cash',
  created_at: '2026-12-06T09:00:00Z',
  items: [{ id: 7, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', quantity: 1, returned_quantity: 0, unit: 'box', line_total: 68 }],
} as unknown as SaleRecord;

/** Every keydown listener the component puts on window. */
function trackKeydownListeners() {
  const live = new Set<any>();
  const add = window.addEventListener.bind(window);
  const remove = window.removeEventListener.bind(window);
  vi.spyOn(window, 'addEventListener').mockImplementation(((type: string, fn: any, opts?: any) => {
    if (type === 'keydown') live.add(fn);
    return add(type, fn, opts);
  }) as any);
  vi.spyOn(window, 'removeEventListener').mockImplementation(((type: string, fn: any, opts?: any) => {
    if (type === 'keydown') live.delete(fn);
    return remove(type, fn, opts);
  }) as any);
  return live;
}

const stub = () => {
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) {
      return json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' });
    }
    if (init?.method === 'POST' && url.includes('/return-preview')) {
      return json(200, { sale_id: 41, refund_amount: 68, company_part: 0, debt_part: 0, net_to_customer: 68, refund_method: 'cash', rails: null });
    }
    return json(200, []);
  }));
};

const view = (sale: SaleRecord | null, onClose = vi.fn()) =>
  render(<AppProvider><POSReturnModal sale={sale} onClose={onClose} onDone={() => {}} /></AppProvider>);

// This dialog is mounted all the time (POSPage renders it with sale={null}), so its Escape listener has to be
// tied to being open. A listener that outlives the dialog takes every Escape on the screen.
describe('POSReturnModal takes Escape only while it is open', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
    stub();
  });

  it('registers no window listener while there is no return to show', () => {
    const live = trackKeydownListeners();
    view(null);
    expect(live.size).toBe(0);
  });

  it('closes on Escape while it is open, and drops the listener when it closes', async () => {
    const live = trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    await waitFor(() => expect(live.size).toBe(1));

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);

    rerender(<AppProvider><POSReturnModal sale={null} onClose={onClose} onDone={() => {}} /></AppProvider>);
    await waitFor(() => expect(live.size).toBe(0));
  });

  it('does not re-register the listener when the page re-renders behind it', async () => {
    const live = trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    await waitFor(() => expect(live.size).toBe(1));
    const handler = Array.from(live)[0];

    // the page hands down a fresh onClose on every render; the listener must not churn with it
    rerender(<AppProvider><POSReturnModal sale={SALE} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);
    rerender(<AppProvider><POSReturnModal sale={SALE} onClose={vi.fn()} onDone={() => {}} /></AppProvider>);
    expect(live.size).toBe(1);
    expect(Array.from(live)[0]).toBe(handler);
  });

  it('still closes the open dialog from the keyboard after a re-render', async () => {
    trackKeydownListeners();
    const onClose = vi.fn();
    const { rerender } = view(SALE, onClose);
    const user = userEvent.setup();
    const q = await screen.findByRole('textbox', { name: /Return quantity|كمية المرتجع/ });
    await user.type(q, '1');

    rerender(<AppProvider><POSReturnModal sale={SALE} onClose={onClose} onDone={() => {}} /></AppProvider>);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});
