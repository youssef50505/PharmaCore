import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { PoliciesModal } from '@/modules/customers/components/PoliciesModal';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const POL = { id: 3, customer_id: 9, company_id: 5, company_name_en: 'MedLife', company_name_ar: 'ميدلايف', member_no: 'M-77', coverage_pct: null, per_invoice_limit: 500, valid_from: '2026-01-01', valid_to: '2026-12-31', is_active: true };

/** The policies request fails the first time, then answers with the policy on file. */
function setup() {
  let attempts = 0;
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/policies')) {
      attempts += 1;
      if (attempts === 1) return Promise.resolve(json(500, { detail: 'The server could not read the policies.' }));
      return Promise.resolve(json(200, [POL]));
    }
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [{ id: 5, name_en: 'MedLife', name_ar: 'ميدلايف', default_coverage_pct: 80, is_active: true }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><PoliciesModal customer={{ id: 9, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
  return () => attempts;
}

describe('PoliciesModal when the policies cannot be read', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('says the list could not be read instead of saying the customer has no insurance', async () => {
    const attempts = setup();
    // a customer with a policy on file must never be shown as uninsured: the pharmacist would bill them as cash
    expect(await screen.findByTestId('policies-failed')).toBeInTheDocument();
    expect(screen.queryByText('No policies yet.')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(await screen.findByText('M-77')).toBeInTheDocument();
    expect(attempts()).toBe(2);
    expect(screen.queryByTestId('policies-failed')).toBeNull();
  });
});
