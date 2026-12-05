import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };

const customer = (orders: number) => ({
  id: 1, etag: '"e1"', code: '1', name_en: 'Customer', name_ar: 'عميل', phone: '0100000001', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: orders, total_spent: 250,
});

function setup(orders: number) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [customer(orders)]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
}

/** «٣ فاتورة» is broken Arabic: the count takes the counted noun's form (فاتورة / فاتورتين / ٣ فواتير). */
describe('CustomersPage invoice count', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('writes five invoices with the plural form, not «٥ فاتورة»', async () => {
    setup(5);
    await waitFor(() => expect(screen.getByText(/عميل/)).toBeInTheDocument());
    expect(screen.getByText(/٥ فواتير/)).toBeInTheDocument();
    expect(screen.queryByText(/٥ فاتورة/)).toBeNull();
  });

  it('drops the numeral for two invoices', async () => {
    setup(2);
    await waitFor(() => expect(screen.getByText(/عميل/)).toBeInTheDocument());
    expect(screen.getByText(/فاتورتين/)).toBeInTheDocument();
  });

  it('keeps the English wording in English', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    setup(1);
    await waitFor(() => expect(screen.getByText(/Customer/)).toBeInTheDocument());
    expect(screen.getByText(/1 order\b/)).toBeInTheDocument();
  });
});
