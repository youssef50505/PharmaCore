import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };

const customer = (id: number) => ({
  id, etag: `"e${id}"`, code: String(id), name_en: `Customer ${id}`, name_ar: '', phone: `010000000${id}`, email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0,
});

const invoice = (number: string, total: number) => ({
  id: number, invoice_number: number, total_amount: total, created_at: '2026-12-01T10:00:00Z',
  payment_method: 'cash', items: [{ name_en: 'Panadol', name_ar: 'بنادول', quantity: 1, unit: 'box', line_total: total }],
});

/** A shop with two customers. Customer 1's purchase history answers only when the test says so. */
function setup() {
  let releaseFirst: (() => void) | null = null;
  const firstAnswer = new Promise<void>((resolve) => { releaseFirst = resolve; });
  let firstAborted = false;

  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/customers/1/purchases')) {
      const signal = init?.signal;
      signal?.addEventListener('abort', () => { firstAborted = true; });
      return firstAnswer.then(() => {
        if (firstAborted) throw new DOMException('Aborted', 'AbortError');
        return json(200, [invoice('INV-A', 100)]);
      });
    }
    if (url.includes('/api/customers/2/purchases')) {
      return Promise.resolve(json(200, [invoice('INV-B', 200)]));
    }
    if (url.includes('/api/customers')) {
      return Promise.resolve(json(200, [customer(1), customer(2)]));
    }
    return Promise.resolve(json(200, []));
  }));

  render(<AppProvider><CustomersPage /></AppProvider>);
  return { release: () => releaseFirst?.(), wasAborted: () => firstAborted };
}

describe('CustomersPage purchase history', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('never shows one customer invoices under another customer name', async () => {
    const { release } = setup();
    await screen.findByText('Customer 1');

    // Open customer 1's history: its answer is still in flight.
    await userEvent.click(screen.getAllByRole('button', { name: 'History' })[0]);
    await screen.findByText(/Customer 1 — Purchases/);

    // Give up on it and open customer 2's history, which answers straight away.
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    await userEvent.click(screen.getAllByRole('button', { name: 'History' })[1]);
    await screen.findByText(/Customer 2 — Purchases/);
    expect(await screen.findByText('INV-B')).toBeInTheDocument();

    // Customer 1's late answer must not land in customer 2's list.
    release();
    await waitFor(() => expect(screen.getByText('INV-B')).toBeInTheDocument());
    expect(screen.queryByText('INV-A')).toBeNull();
  });

  it('drops the request for a history the pharmacist closed', async () => {
    const { release, wasAborted } = setup();
    await screen.findByText('Customer 1');
    await userEvent.click(screen.getAllByRole('button', { name: 'History' })[0]);
    await screen.findByText(/Customer 1 — Purchases/);
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    release();
    await waitFor(() => expect(wasAborted()).toBe(true));
    expect(screen.queryByText('INV-A')).toBeNull();
  });
});
