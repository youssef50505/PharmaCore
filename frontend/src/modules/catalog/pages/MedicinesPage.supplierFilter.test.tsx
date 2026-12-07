import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MedicinesPage } from '@/modules/catalog/pages/MedicinesPage';
import { json } from '@/test/helpers';

/** "What came from this supplier" is a filter on the medicines screen (#1868).
 *
 * A supplier is a fact about the batches, not a column on the medicine, so the screen only passes the id and the
 * server decides. A role that cannot open the suppliers page must still see its medicines: a refused read leaves the
 * filter out instead of breaking the page.
 */
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIERS = [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }, { id: 9, name_en: 'Multipharma', name_ar: 'ملتي فارما' }];

const withTotal = (body: unknown, total: number) =>
  new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json', 'X-Total-Count': String(total) } });

function setup(opts: { suppliersFail?: boolean } = {}) {
  const calls: string[] = [];
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'en');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    const u = String(url);
    if (u.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (u.includes('/api/suppliers')) {
      calls.push(`GET ${u}`);
      return Promise.resolve(opts.suppliersFail ? json(403, { detail: 'forbidden' }) : json(200, SUPPLIERS));
    }
    if (u.includes('/api/medicines')) {
      calls.push(`GET ${u}`);
      return Promise.resolve(withTotal([], 0));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><MedicinesPage /></AppProvider>);
  return calls;
}

describe('the supplier filter', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('lists the suppliers and sends the chosen one to the server', async () => {
    const calls = setup();
    const select = await screen.findByLabelText('Filter by supplier');
    expect(screen.getByText('All Suppliers')).toBeInTheDocument();
    fireEvent.change(select, { target: { value: '9' } });
    await waitFor(() => {
      expect(calls.some((c) => c.includes('/api/medicines') && c.includes('supplier_id=9'))).toBe(true);
    });
  });

  it('leaves the filter out when the supplier list cannot be read', async () => {
    setup({ suppliersFail: true });
    await waitFor(() => expect(screen.queryByLabelText('Filter by supplier')).toBeNull());
    // the page still loaded its medicines
    expect(await screen.findByPlaceholderText(/Search by AR\/EN/)).toBeInTheDocument();
  });
});
