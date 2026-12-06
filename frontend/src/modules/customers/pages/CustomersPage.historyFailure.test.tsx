import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const customer = {
  id: 1, etag: '"e1"', code: '1', name_en: 'Customer 1', name_ar: '', phone: '0100000001', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 3, total_spent: 300,
};
const invoice = { id: 1, invoice_number: 'INV-1', total_amount: 100, created_at: '2026-12-01T10:00:00Z', payment_method: 'cash', items: [] };

/** The purchase history answers 500 the first time, then lists one invoice. */
function setup() {
  let attempts = 0;
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/customers/1/purchases')) {
      attempts += 1;
      if (attempts === 1) return Promise.resolve(json(500, { detail: 'The history could not be read.' }));
      return Promise.resolve(json(200, [invoice]));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [customer]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
  return () => attempts;
}

describe('CustomersPage purchase history when it cannot be read', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('does not claim the customer has no invoices, and can be asked again', async () => {
    const attempts = setup();
    await screen.findByText('Customer 1');
    await userEvent.click(screen.getByRole('button', { name: 'History' }));

    // the panel used to say "No purchase invoices yet." for a customer with three of them
    expect(await screen.findByTestId('history-failed')).toBeInTheDocument();
    expect(screen.queryByText('No purchase invoices yet.')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(await screen.findByText('INV-1')).toBeInTheDocument();
    expect(attempts()).toBe(2);
    expect(screen.queryByTestId('history-failed')).toBeNull();
  });
});
