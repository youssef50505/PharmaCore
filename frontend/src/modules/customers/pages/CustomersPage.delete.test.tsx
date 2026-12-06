import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const customer = {
  id: 5, etag: '"e5"', code: '5', name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550101', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0,
};

/** The list answers with the duplicate until the delete succeeds, then with nothing. */
function setup(answer?: Response) {
  let deleted = false;
  const deletes: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (init?.method === 'DELETE') {
      deletes.push(url);
      if (answer) return Promise.resolve(answer);
      deleted = true;
      return Promise.resolve(json(200, { status: 'deleted', id: 5 }));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, deleted ? [] : [{ ...customer }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
  return deletes;
}

describe('CustomersPage: removing a duplicate card', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
  });

  it('asks first, then removes the card and the list drops it', async () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const deletes = setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /delete/i }));

    await waitFor(() => expect(deletes).toEqual(['/api/customers/5']));
    expect(ask).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByText('Mona Adel')).toBeNull());
  });

  it('does nothing when the person says no', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    const deletes = setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /delete/i }));
    expect(deletes).toEqual([]);
    expect(screen.getByText('Mona Adel')).toBeInTheDocument();
  });

  it('keeps the card and says why when the customer has invoices', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    setup(json(409, { detail: 'This customer has invoices, payments or an insurance policy on file; the card cannot be deleted.', code: 'customer_has_history' }));
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /delete/i }));
    expect(await screen.findByText(/invoices, payments or an insurance policy/i)).toBeInTheDocument();
    expect(screen.getByText('Mona Adel')).toBeInTheDocument();
  });
});
