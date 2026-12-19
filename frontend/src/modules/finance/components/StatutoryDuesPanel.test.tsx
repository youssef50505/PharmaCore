import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { StatutoryDuesPanel } from '@/modules/finance/components/StatutoryDuesPanel';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['finance'] } };

const dues = (taxLeft: number, total: number) => ({
  payables: [
    { code: '2200', what: 'employee insurance withheld', credited: 1596, settled: 0, outstanding: 1596 },
    { code: '2210', what: 'income tax withheld', credited: 6764, settled: 6764 - taxLeft, outstanding: taxLeft },
    { code: '2220', what: 'employer insurance share', credited: 0, settled: 0, outstanding: 0 },
  ],
  total_outstanding: total,
  settlements: [],
});

// Paying the tax office closes the tax payable and nothing else: the screen sends the payable's own name, so the
// backend never has to guess which office the money went to (#1319).
describe('StatutoryDuesPanel', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  function setup(opts: { after?: ReturnType<typeof dues>; failWith?: { status: number; code: string } } = {}) {
    const posts: any[] = [];
    let paid = false;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/ledger/statutory-dues/settlements') && init?.method === 'POST') {
        posts.push({ url, body: JSON.parse(init.body) });
        if (opts.failWith) {
          return Promise.resolve(json(opts.failWith.status, { detail: 'refused', code: opts.failWith.code }));
        }
        paid = true;
        return Promise.resolve(json(200, { settlement: { id: 1 }, outstanding: {} }));
      }
      if (url.includes('/api/ledger/statutory-dues')) {
        const body = paid && opts.after ? opts.after : dues(6764, 8360);
        return Promise.resolve(json(200, body));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><StatutoryDuesPanel /></AppProvider>);
    return posts;
  }

  it('shows accrued, paid and left per office, and pays the tax alone', async () => {
    const posts = setup({ after: dues(0, 1596) });
    const taxRow = await screen.findByTestId('dues-row-2210');
    expect(taxRow.textContent).toContain('EGP 6,764.00');

    fireEvent.click(within(taxRow).getByRole('button', { name: /Pay/i }));
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '6764' } });
    fireEvent.click(screen.getByRole('button', { name: /Record payment/i }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.authority).toBe('tax');
    expect(posts[0].body.amount).toBe(6764);
    // the tax payable is clear afterwards, and the insurance payable is untouched
    await waitFor(() => expect(screen.getByTestId('dues-row-2210').textContent).toContain('EGP 0.00'));
    expect(screen.getByTestId('dues-row-2200').textContent).toContain('EGP 1,596.00');
    expect(screen.getByTestId('dues-msg').textContent).toMatch(/Payment recorded/i);
  });

  it('takes one receipt that covers more than one office, with each share on its own line', async () => {
    const posts = setup({ after: dues(0, 0) });
    await screen.findByTestId('dues-row-2210');
    // each office on its own line, with what is still owed on it
    fireEvent.click(screen.getByRole('button', { name: /One remittance, several offices/i }));
    const insuranceLine = await screen.findByTestId('split-row-2200');
    const taxLine = screen.getByTestId('split-row-2210');
    expect(insuranceLine.textContent).toContain('EGP 1,596.00');
    expect(taxLine.textContent).toContain('EGP 6,764.00');

    fireEvent.change(screen.getByLabelText('Share of Social insurance (employees)'), { target: { value: '1596' } });
    fireEvent.change(screen.getByLabelText('Share of Income tax'), { target: { value: '6764' } });
    fireEvent.click(screen.getByRole('button', { name: /Record the remittance/i }));

    await waitFor(() => expect(posts).toHaveLength(1));
    // the amount is the sum of the three shares, never a number of its own
    expect(posts[0].body.amount).toBe(8360);
    expect(posts[0].body.insurance_amount).toBe(1596);
    expect(posts[0].body.tax_amount).toBe(6764);
    expect(posts[0].body.employer_amount).toBe(0);
    expect(posts[0].body.authority).toBeUndefined();
    await waitFor(() => expect(screen.getByTestId('dues-msg').textContent).toMatch(/Payment recorded/i));
  });

  it('says there is nothing to pay instead of showing an empty table', async () => {
    setup();
    // the panel asks the server, which reports nothing owed: the empty state is a sentence, not a blank screen
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/ledger/statutory-dues')) {
        return Promise.resolve(json(200, { payables: [], total_outstanding: 0, settlements: [] }));
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><StatutoryDuesPanel /></AppProvider>);
    await waitFor(() => expect(screen.getAllByTestId('dues-empty').length).toBeGreaterThan(0));
  });

  it('tells the person the month is closed rather than showing a raw error', async () => {
    const posts = setup({ failWith: { status: 409, code: 'period_closed' } });
    const taxRow = await screen.findByTestId('dues-row-2210');
    fireEvent.click(within(taxRow).getByRole('button', { name: /Pay/i }));
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: /Record payment/i }));
    await waitFor(() => expect(posts).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId('dues-err').textContent).toMatch(/closed/i));
  });
});
