import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { PartyOpeningPanel } from '@/modules/finance/components/PartyOpeningPanel';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['ledger'] } };

function setup(recorded: any[] = []) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [{ id: 7, name_en: 'Nile Pharma', name_ar: 'النيل', balance_due: 0 }]));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [{ id: 9, name_en: 'Mona', name_ar: 'منى', debt_balance: 0 }]));
    if (url.includes('/opening-balances/parties') && init?.method === 'POST') { posts.push({ url, body: JSON.parse(init.body) }); return Promise.resolve(json(200, { created: 1 })); }
    if (url.includes('/opening-balances/parties')) return Promise.resolve(json(200, { parties: recorded }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><PartyOpeningPanel asOf="2026-12-01" /></AppProvider>);
  return posts;
}

describe('PartyOpeningPanel', () => {
  beforeEach(() => { vi.unstubAllGlobals(); localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); });

  it('posts only the typed amounts, with the date', async () => {
    const posts = setup();
    const input = await screen.findByLabelText('Nile Pharma');
    await userEvent.type(input, '1200.5');
    await userEvent.click(screen.getByRole('button', { name: 'Save these balances' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual({ as_of: '2026-12-01', suppliers: [{ id: 7, amount: 1200.5 }], customers: [], already_in_balance: false });
  });

  it('shows a recorded amount read-only with a correction button, no input', async () => {
    setup([{ kind: 'supplier', party_id: 7, amount: 300 }]);
    expect(await screen.findByTestId('party-recorded-supplier-7')).toBeInTheDocument();
    expect(screen.queryByLabelText('Nile Pharma')).toBeNull();
    expect(screen.getByRole('button', { name: 'Correct' })).toBeInTheDocument();
  });

  it('says how many suppliers are shown when the page is not the whole list', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/suppliers')) {
        return Promise.resolve(new Response(JSON.stringify([{ id: 7, name_en: 'Nile Pharma', name_ar: 'النيل', balance_due: 0 }]), {
          status: 200, headers: { 'content-type': 'application/json', 'X-Total-Count': '1800' },
        }));
      }
      if (url.includes('/api/customers')) return Promise.resolve(json(200, [{ id: 9, name_en: 'Mona', name_ar: 'منى', debt_balance: 0 }]));
      return Promise.resolve(json(200, { parties: [] }));
    }));
    render(<AppProvider><PartyOpeningPanel asOf="2026-12-01" /></AppProvider>);
    const note = await screen.findByTestId('party-opening-supplier-cap');
    expect(note).toHaveTextContent('Showing 1 of 1,800');
    expect(note).toHaveTextContent('search on the Suppliers page');
  });

  it('refuses to save with nothing typed', async () => {
    const posts = setup();
    await screen.findByLabelText('Nile Pharma');
    await userEvent.click(screen.getByRole('button', { name: 'Save these balances' }));
    expect(await screen.findByText('Type at least one amount.')).toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });
});
