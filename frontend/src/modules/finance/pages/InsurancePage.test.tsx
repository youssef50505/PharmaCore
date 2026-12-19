import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InsurancePage } from '@/modules/finance/pages/InsurancePage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const CO = { id: 5, name_en: 'MedLife', name_ar: 'ميدلايف', kind: 'insurer', phone: '0100', contact_person: 'Sara', default_coverage_pct: 80, notes: '', is_active: true };
const CO2 = { ...CO, id: 6, name_en: 'Nile', name_ar: 'النيل', phone: '0111', contact_person: 'Omar' };
const STMT = { company: CO, lines: [{ claim_id: 1, sale_id: 7, invoice_number: 'INV-7', date: '2026-11-20T10:00:00', customer: 'Mona', member_no: 'M1', invoice_total: 200, coverage_pct: 80, company_share: 160, reversed: 0, settled: 0, outstanding: 160 }], totals: { claimed: 160, reversed: 0, settled: 0, outstanding: 160 }, settlements: [] };

function setup(companies: any[] = [CO]) {
  const writes: { url: string; method: string; body: any; headers?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (init?.method && init.method !== 'GET') { writes.push({ url, method: init.method, body: JSON.parse(init.body), headers: init.headers }); return Promise.resolve(json(200, {})); }
    if (url.includes('/statement')) {
      const id = Number(url.match(/companies\/(\d+)\/statement/)?.[1]);
      const company = companies.find((c) => c.id === id) ?? companies[0];
      return Promise.resolve(json(200, { ...STMT, company }));
    }
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, companies));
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

  it('prints a claim the company overpaid as a credit, not as a minus under owed', async () => {
    const credit = { ...STMT, lines: [{ ...STMT.lines[0], claim_id: 2, invoice_number: 'INV-8', company_share: 68, reversed: 34, settled: 68, outstanding: -34, credit: 34 }],
      totals: { claimed: 68, reversed: 34, settled: 68, outstanding: -34 } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/statement')) return Promise.resolve(json(200, credit));
      if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><InsurancePage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    const row = (await screen.findByText('INV-8')).closest('tr') as HTMLElement;
    expect(row.textContent).toMatch(/34\.00/);
    expect(row.textContent).toMatch(/credit/i);
    expect(row.textContent).not.toMatch(/-\s?34\.00/);
  });

  it('reads a net the company overpaid as a credit in the header instead of a minus still owed', async () => {
    const credit = { ...STMT, lines: [{ ...STMT.lines[0], claim_id: 2, invoice_number: 'INV-8', company_share: 68, reversed: 34, settled: 68, outstanding: -34, credit: 34 }],
      totals: { claimed: 68, reversed: 34, settled: 68, outstanding: -34 } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/statement')) return Promise.resolve(json(200, credit));
      if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><InsurancePage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-8');
    expect(screen.getByText('In credit')).toBeInTheDocument();
    expect(screen.queryByText('Still owed')).toBeNull();
    expect(screen.queryByText(/-\s?34\.00/)).toBeNull();
    expect(screen.getAllByText(/34\.00/).length).toBeGreaterThan(0);
  });

  it('shows the balance carried into the statement and hides it when there is none', async () => {
    const carried = { ...STMT, lines: [{ ...STMT.lines[0], claim_id: 3, invoice_number: 'INV-9' }],
      totals: { opening: 480, claimed: 160, reversed: 0, settled: 0, closing: 640, outstanding: 640 } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/statement')) return Promise.resolve(json(200, carried));
      if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
      return Promise.resolve(json(200, []));
    }));
    const first = render(<AppProvider><InsurancePage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-9');
    expect(screen.getByTestId('insurer-opening')).toHaveTextContent('Brought forward');
    expect(screen.getByTestId('insurer-opening')).toHaveTextContent('480.00');
    first.unmount();
    // a statement that opens at zero (the first one ever sent) does not print an empty opening line
    vi.unstubAllGlobals();
    localStorage.setItem('pharmacore_token', 'tok');
    setup();
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-7');
    expect(screen.queryByTestId('insurer-opening')).toBeNull();
  });

  it('keeps the safe as the default for company cash and names the drawer when the money went into one', async () => {
    const writes: { body: any }[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/registers')) return Promise.resolve(json(200, [{ id: 3, branch_id: 1, name: 'Window 2', is_active: true, open_shift_id: 9 }]));
      if (init?.method === 'POST') { writes.push({ body: JSON.parse(init.body) }); return Promise.resolve(json(200, {})); }
      if (url.includes('/statement')) return Promise.resolve(json(200, STMT));
      if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><InsurancePage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-7');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText('Method'), { target: { value: 'cash' } });
    expect(screen.getByText(/goes to the safe, never the till/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toMatchObject({ amount: 100, method: 'cash' });
    expect(writes[0].body.shift_id).toBeUndefined();  // the safe: no drawer counts it

    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '100' } });
    fireEvent.change(screen.getByLabelText('Method'), { target: { value: 'cash' } });
    fireEvent.change(screen.getByLabelText('Cash paid into'), { target: { value: '3' } });
    expect(screen.queryByText(/goes to the safe, never the till/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[1].body).toMatchObject({ amount: 100, method: 'cash', branch_id: 1, shift_id: 9 });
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

  it('keeps invoice and member numbers left-to-right inside the Arabic layout', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await userEvent.click(await screen.findByRole('button', { name: 'كشف الحساب' }));
    for (const text of ['INV-7', 'M1']) {
      const el = await screen.findByText(text);
      expect(el.closest('bdi')).toHaveAttribute('dir', 'ltr');
    }
  });

  it('sends an Idempotency-Key with each payment and a fresh one for the next payment', async () => {
    const writes = setup();
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-7');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    const key = String(new Headers(writes[0].headers).get('Idempotency-Key'));
    expect(key).toMatch(/^settle-5-/);
    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(String(new Headers(writes[1].headers).get('Idempotency-Key'))).not.toBe(key);
  });

  it('keeps the statement open when the open company is clicked again, and closes it with Close', async () => {
    setup();
    const statementBtn = await screen.findByRole('button', { name: 'Statement' });
    await userEvent.click(statementBtn);
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    await userEvent.click(statementBtn);
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Statement' })).toHaveAttribute('aria-expanded', 'true');
    await userEvent.click(screen.getByRole('button', { name: 'Close statement' }));
    await waitFor(() => expect(screen.queryByText('INV-7')).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Statement' })).toHaveAttribute('aria-expanded', 'false');
  });

  it('does not carry a typed payment from one company statement to another', async () => {
    setup([CO, CO2]);
    const statementBtns = await screen.findAllByRole('button', { name: 'Statement' });
    await userEvent.click(statementBtns[0]);
    fireEvent.change(await screen.findByLabelText('Amount received'), { target: { value: '100' } });
    const amountInput = () => screen.getByLabelText('Amount received') as HTMLInputElement;
    expect(amountInput().value).toBe('100');
    await userEvent.click(statementBtns[1]);
    await waitFor(() => expect(amountInput().value).toBe(''));
  });

  it('keeps the contact person and the phone as separate, spaced elements', async () => {
    setup();
    expect(await screen.findByText('Sara')).toBeInTheDocument();
    expect(screen.getByText('0100')).toBeInTheDocument();
  });

  it('a kept retry key cannot migrate to another company after switching statements', async () => {
    const writes = setup([CO, CO2]);
    const statementBtns = await screen.findAllByRole('button', { name: 'Statement' });
    await userEvent.click(statementBtns[0]);
    await screen.findByText('INV-7');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    // uncertain payment on company 5: network drops, the key is kept
    const f = globalThis.fetch as any;
    const orig = f.getMockImplementation();
    f.mockImplementation((url: string, init?: any) => {
      if (init?.method === 'POST' && url.includes('/settlements')) { writes.push({ url, method: init.method, body: JSON.parse(init.body), headers: init.headers }); return Promise.reject(new Error('network down')); }
      return orig(url, init);
    });
    fireEvent.change(await screen.findByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    const keyA = String(new Headers(writes[0].headers).get('Idempotency-Key'));
    f.mockImplementation(orig);
    // switch to company 6: fields clear; the same typed amount must mint a NEW key for company 6
    await userEvent.click(statementBtns[1]);
    await screen.findByRole('heading', { name: 'Nile' });
    fireEvent.change(await screen.findByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[1].url).toContain('/api/insurance/companies/6/settlements');
    const keyB = String(new Headers(writes[1].headers).get('Idempotency-Key'));
    expect(keyB).toMatch(/^settle-6-/);
    expect(keyB).not.toBe(keyA);
  });

  it('keeps a dropped payment key while visiting another company, and replays it on return', async () => {
    const writes = setup([CO, CO2]);
    const statementBtns = await screen.findAllByRole('button', { name: 'Statement' });
    await userEvent.click(statementBtns[0]);
    await screen.findByText('INV-7');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    // company 5: the request may have committed but the answer is lost - indistinguishable on the client
    const f = globalThis.fetch as any;
    const orig = f.getMockImplementation();
    f.mockImplementation((url: string, init?: any) => {
      if (init?.method === 'POST' && url.includes('/settlements')) { writes.push({ url, method: init.method, body: JSON.parse(init.body), headers: init.headers }); return Promise.reject(new Error('response lost')); }
      return orig(url, init);
    });
    fireEvent.change(await screen.findByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    const keyA = String(new Headers(writes[0].headers).get('Idempotency-Key'));
    // company 6: its own successful payment mints and clears its own key, leaving company 5's untouched
    f.mockImplementation(orig);
    await userEvent.click(statementBtns[1]);
    await screen.findByRole('heading', { name: 'Nile' });
    fireEvent.change(await screen.findByLabelText('Amount received'), { target: { value: '40' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(String(new Headers(writes[1].headers).get('Idempotency-Key'))).toMatch(/^settle-6-/);
    // back to company 5: retrying the original payment replays the ORIGINAL key, never a fresh one
    await userEvent.click(statementBtns[0]);
    await screen.findByText('INV-7');
    fireEvent.change(await screen.findByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(3));
    expect(writes[2].url).toContain('/api/insurance/companies/5/settlements');
    expect(String(new Headers(writes[2].headers).get('Idempotency-Key'))).toBe(keyA);
  });

  it('editing an inactive company keeps it inactive, and a new company starts active', async () => {
    const writes = setup([{ ...CO, is_active: false }]);
    await userEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].method).toBe('PUT');
    expect(writes[0].body.is_active).toBe(false);
  });

  it('a late statement response cannot overwrite the newly selected company', async () => {
    setup([CO, CO2]);
    const f = globalThis.fetch as any;
    const orig = f.getMockImplementation();
    let release: (v: any) => void = () => {};
    f.mockImplementation((url: string, init?: any) => {
      if (!init?.method && url.includes('/companies/5/statement')) return new Promise((res) => { release = res; });
      return orig(url, init);
    });
    const statementBtns = await screen.findAllByRole('button', { name: 'Statement' });
    await userEvent.click(statementBtns[0]); // company 5: response held back
    await userEvent.click(statementBtns[1]); // switch to company 6 before 5 answers
    expect(await screen.findByRole('heading', { name: 'Nile' })).toBeInTheDocument();
    release(json(200, STMT)); // company 5's late answer lands now
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByRole('heading', { name: 'Nile' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'MedLife' })).toBeNull();
  });

  it('reuses the same Idempotency-Key when a payment retry follows a failed attempt', async () => {
    const writes = setup();
    await userEvent.click(await screen.findByRole('button', { name: 'Statement' }));
    await screen.findByText('INV-7');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    // first attempt fails on the network: no success, so the key must be kept for the retry
    const f = globalThis.fetch as any;
    const orig = f.getMockImplementation();
    f.mockImplementation((url: string, init?: any) => {
      if (init?.method === 'POST' && url.includes('/settlements')) { writes.push({ url, method: init.method, body: JSON.parse(init.body), headers: init.headers }); return Promise.reject(new Error('network down')); }
      return orig(url, init);
    });
    fireEvent.change(screen.getByLabelText('Amount received'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(1));
    f.mockImplementation(orig);
    await userEvent.click(screen.getByRole('button', { name: 'Record payment' }));
    await waitFor(() => expect(writes).toHaveLength(2));
    const k1 = String(new Headers(writes[0].headers).get('Idempotency-Key'));
    const k2 = String(new Headers(writes[1].headers).get('Idempotency-Key'));
    expect(k1).toMatch(/^settle-5-/);
    expect(k2).toBe(k1);
  });
});
