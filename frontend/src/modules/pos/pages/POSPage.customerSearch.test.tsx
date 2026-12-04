import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };
const SARA = { id: 7, code: '7', name_en: 'Sara', name_ar: 'سارة', phone: '01110000007', address: '2 Palm St' };
// the shop's thousandth-and-later customer: not in the list the till loaded at start-up
const FARIDA = { id: 1500, code: '1500', name_en: 'Farida', name_ar: 'فريدة', phone: '0100 555 1234', address: 'Giza' };

function stub(remote: unknown[], opts: { remoteFails?: boolean } = {}) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/customers/recent')) return Promise.resolve(json(200, []));
    if (url.includes('/api/customers?search=')) {
      return Promise.resolve(opts.remoteFails ? json(500, { detail: 'down' }) : json(200, remote));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [SARA]));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, []));
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><POSPage /></AppProvider>);
  return calls;
}

describe('POSPage customer search', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('finds a customer the till did not load, by the number as it is typed', async () => {
    stub([FARIDA]);
    const box = await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
    await userEvent.type(box, '01005551234');
    // the server answers with the customer whose number is stored with spaces
    expect(await screen.findByText('Farida')).toBeInTheDocument();
    await userEvent.click(screen.getByText('Farida'));
    expect((await screen.findAllByDisplayValue(/Farida/)).length).toBeGreaterThan(0);
  });

  it('asks the server only once the term is worth a query', async () => {
    const calls = stub([FARIDA]);
    const box = await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
    await userEvent.type(box, '0');
    await new Promise((r) => setTimeout(r, 400)); // past the debounce
    expect(calls.filter((u) => u.includes('/api/customers?search='))).toHaveLength(0);
  });

  it('still matches what the till already has when the server search fails', async () => {
    stub([], { remoteFails: true });
    const box = await screen.findByPlaceholderText('Customer: no. / name / phone (Alt+C)');
    await userEvent.type(box, 'Sara');
    expect(await screen.findByText('Sara')).toBeInTheDocument();
  });
});
