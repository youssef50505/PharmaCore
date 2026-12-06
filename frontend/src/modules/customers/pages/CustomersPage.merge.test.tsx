import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const customer = {
  id: 5, etag: '"e5"', code: '5', name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550101', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0,
};

function setup(role: string) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) {
      return Promise.resolve(json(200, { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' }));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [{ ...customer }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
}

describe('CustomersPage: joining two cards', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
  });

  it('offers the merge to the owner/admin', async () => {
    setup('admin');
    expect(await screen.findByRole('button', { name: /merge/i })).toBeInTheDocument();
  });

  it('does not offer the merge to a pharmacist', async () => {
    setup('pharmacist');
    await screen.findByText('Mona Adel');
    expect(screen.queryByRole('button', { name: /merge/i })).toBeNull();
  });
});
