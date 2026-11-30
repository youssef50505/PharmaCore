import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InsurancePage } from '@/modules/finance/pages/InsurancePage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const CO = { id: 5, name_en: 'MedLife', name_ar: 'ميدلايف', kind: 'insurer', phone: '0100', contact_person: 'Sara', default_coverage_pct: 80, notes: '', is_active: true };
const STMT = { company: CO, lines: [{ claim_id: 1, sale_id: 7, invoice_number: 'INV-7', date: '2026-11-20T10:00:00', customer: 'Mona', member_no: 'M1', invoice_total: 200, coverage_pct: 80, company_share: 160, reversed: 0, settled: 0, outstanding: 160 }], totals: { claimed: 160, reversed: 0, settled: 0, outstanding: 160 }, settlements: [] };

function setup() {
  const writes: { url: string; method: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (init?.method && init.method !== 'GET') { writes.push({ url, method: init.method, body: JSON.parse(init.body) }); return Promise.resolve(json(200, {})); }
    if (url.includes('/statement')) return Promise.resolve(json(200, STMT));
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InsurancePage /></AppProvider>);
  return writes;
}

describe('InsurancePage', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('adds a company with a numeric coverage and refuses an out-of-range one', async () => {
    const writes = setup();
    await screen.findByText('MedLife');
    await userEvent.type(screen.getByLabelText('Name (English)'), 'Axa');
    fireEvent.change(screen.getByLabelText('Default coverage %'), { target: { value: '120' } });
    await userEvent.click(screen.getByRole('button', { name: 'Add company' }));
    expect(writes).toHaveLength(0);
    fireEvent.change(screen.getByLabelText('Default coverage %'), { target: { value: '70' } });
    await userEvent.click(screen.getByRole('button', { name: 'Add company' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ method: 'POST', body: { name_en: 'Axa', default_coverage_pct: 70, kind: 'insurer' } });
  });

  it('takes Arabic-Indic digits in the coverage field', async () => {
    const writes = setup();
    await screen.findByText('MedLife');
    await userEvent.type(screen.getByLabelText('Name (English)'), 'Axa');
    fireEvent.change(screen.getByLabelText('Default coverage %'), { target: { value: '٧٥' } });
    await userEvent.click(screen.getByRole('button', { name: 'Add company' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({ default_coverage_pct: 75 });
  });

  it('shows the statement and records a payment only up to what is owed, after a confirm', async () => {
    const writes = setup();
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    const amount = screen.getByLabelText('Amount received');
    fireEvent.change(amount, { target: { value: '500' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    expect(writes).toHaveLength(0);
    fireEvent.change(amount, { target: { value: '100' } });
    const c = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    expect(writes).toHaveLength(0);
    c.mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].url).toContain('/api/insurance/companies/5/settlements');
    expect(writes[0].body).toMatchObject({ amount: 100, method: 'bank' });
  });

  it('takes Arabic-Indic digits in the payment amount', async () => {
    const writes = setup();
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-7');
    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '١٠٠' } });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({ amount: 100 });
  });
});
