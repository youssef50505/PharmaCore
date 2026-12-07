import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

/** One strip of one tablet is a question until a person answers it (#1868).
 *
 * The screen shows how many medicines nobody has checked, lists exactly those when the chip is on, and offers the
 * group confirmation only for a filter the person chose - never for the whole catalogue.
 */
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

const withTotal = (body: unknown, total: number) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'content-type': 'application/json', 'X-Total-Count': String(total) },
  });

function setup() {
  const calls: string[] = [];
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'en');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    const u = String(url);
    if (u.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (u.includes('/confirm-packaging')) {
      calls.push(`${init?.method || 'GET'} ${u}`);
      return Promise.resolve(json(200, { confirmed: 2, filter: 'search=Aug' }));
    }
    if (u.includes('/api/medicines')) {
      calls.push(`${init?.method || 'GET'} ${u}`);
      return Promise.resolve(withTotal([], u.includes('packaging_unconfirmed') ? 4 : 9));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><MedicinesPage /></AppProvider>);
  return calls;
}

describe('packaging nobody has confirmed', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('names how many medicines are waiting for an answer', async () => {
    setup();
    expect(await screen.findByText('Packaging unconfirmed (4)')).toBeInTheDocument();
  });

  it('lists exactly those rows when the chip is on', async () => {
    const calls = setup();
    const chip = await screen.findByRole('checkbox', { name: /Packaging unconfirmed/ });
    fireEvent.click(chip);
    await waitFor(() => {
      expect(calls.some((c) => c.startsWith('GET') && c.includes('packaging_unconfirmed=true'))).toBe(true);
    });
  });

  it('offers the group confirmation only once a filter is chosen, and posts that filter', async () => {
    const calls = setup();
    expect(screen.queryByText(/Confirmed this group's packaging/)).toBeNull();
    fireEvent.change(await screen.findByPlaceholderText(/Search by AR\/EN/), { target: { value: 'Aug' } });
    const button = await screen.findByText(/Confirmed this group's packaging \(4\)/);
    fireEvent.click(button);
    await waitFor(() => {
      expect(calls.some((c) => c.startsWith('POST') && c.includes('/api/medicines/confirm-packaging?search=Aug'))).toBe(true);
    });
  });
});
