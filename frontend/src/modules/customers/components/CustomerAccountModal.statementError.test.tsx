import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomerAccountModal } from '@/modules/customers/components/CustomerAccountModal';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 2, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const ST = {
  opening_balance: 0,
  lines: [{ date: '2026-11-10T10:00:00', type: 'sale', reference: 'INV-3', description: '', debit: 300, credit: 0, balance: 300 }],
  closing_balance: 300, current_debt_balance: 300, unreconciled: 0,
};

/** The statement request fails the first time, then answers. */
function setup() {
  let attempts = 0;
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/statement')) {
      attempts += 1;
      if (attempts === 1) return Promise.resolve(json(500, { detail: 'The statement could not be read.' }));
      return Promise.resolve(json(200, ST));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomerAccountModal customer={{ id: 4, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
  return () => attempts;
}

describe('CustomerAccountModal when the statement cannot be read', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('says so instead of leaving the account blank, and can be retried', async () => {
    const attempts = setup();
    // the dialog used to stay empty: no figures, no payment box, and a Print button that never enables
    expect(await screen.findByTestId('statement-failed')).toHaveTextContent('Could not load the account');
    const retry = await screen.findByRole('button', { name: /try again/i });
    await userEvent.click(retry);
    expect(await screen.findByText('INV-3')).toBeInTheDocument();
    expect(attempts()).toBe(2);
    await waitFor(() => expect(screen.queryByRole('button', { name: /try again/i })).toBeNull());
  });
});
