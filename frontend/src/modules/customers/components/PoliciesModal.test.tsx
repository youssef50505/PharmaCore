import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { PoliciesModal } from '@/modules/customers/components/PoliciesModal';
import { json } from '@/test/helpers';

const mk = (role: string) => ({ id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' });
const POL = { id: 3, customer_id: 9, company_id: 5, company_name_en: 'MedLife', company_name_ar: 'ميدلايف', member_no: 'M-77', coverage_pct: null, per_invoice_limit: 500, valid_from: '2026-01-01', valid_to: '2026-12-31', is_active: true };

function setup(role: string) {
  const writes: { url: string; method: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, mk(role)));
    if (init?.method && init.method !== 'GET') { writes.push({ url, method: init.method, body: JSON.parse(init.body) }); return Promise.resolve(json(200, {})); }
    if (url.includes('/policies')) return Promise.resolve(json(200, [POL]));
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [{ id: 5, name_en: 'MedLife', name_ar: 'ميدلايف', default_coverage_pct: 80, is_active: true }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><PoliciesModal customer={{ id: 9, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
  return writes;
}

describe('PoliciesModal', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('lets the owner add a policy that uses the company default coverage', async () => {
    const writes = setup('admin');
    expect(await screen.findByText('M-77')).toBeInTheDocument();
    expect(screen.getByText('Company default')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Add policy' }));
    expect(writes).toHaveLength(0);
    await userEvent.selectOptions(screen.getByLabelText('Company'), '5');
    fireEvent.change(screen.getByLabelText('Member no'), { target: { value: 'X1' } });
    await userEvent.click(screen.getByRole('button', { name: 'Add policy' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ method: 'POST', url: expect.stringContaining('/api/customers/9/policies'), body: { company_id: 5, member_no: 'X1', coverage_pct: null, per_invoice_limit: null } });
  });

  it('shows policies read-only to anyone who is not the owner', async () => {
    setup('pharmacist');
    expect(await screen.findByText('M-77')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add policy' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
  });

  it('accepts Arabic-Indic digits in coverage and limit', async () => {
    const writes = setup('admin');
    expect(await screen.findByText('M-77')).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Company'), '5');
    fireEvent.change(screen.getByLabelText('Member no'), { target: { value: 'X2' } });
    fireEvent.change(screen.getByLabelText(/Own coverage %/), { target: { value: '٧٥' } });
    fireEvent.change(screen.getByLabelText(/Limit per invoice/), { target: { value: '٣٠٠' } });
    await userEvent.click(screen.getByRole('button', { name: 'Add policy' }));
    await waitFor(() => expect(writes.length).toBeGreaterThan(0));
    expect(writes[0].body.coverage_pct).toBe(75);
    expect(writes[0].body.per_invoice_limit).toBe(300);
  });
});
