import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { StockLedgerPage } from '@/modules/inventory/pages/StockLedgerPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const row = { medicine_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: '1', opening: 10, received: 20, sold: -8, customer_returned: 0, supplier_returned: 0, counted: 0, adjusted: 0, disposed: 0, transferred_in: 0, transferred_out: 0, other: 0, closing: 22, on_hand_now: 20, difference: -2 };

function setup(rows: any[]) {
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    urls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/inventory/stock-ledger')) return Promise.resolve(res(200, { date_from: '2026-11-01', date_to: '2026-11-30', total: rows.length, rows, totals: { opening: 10, received: 20, sold: -8, closing: 22, on_hand_now: 20 } }));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><StockLedgerPage /></AppProvider>);
  return urls;
}

describe('StockLedgerPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows movements, closing and flags a mismatch with the shelf', async () => {
    setup([row]);
    expect(await screen.findByText('Panadol')).toBeInTheDocument();
    expect(screen.getByText('+20')).toBeInTheDocument();
    expect(screen.getAllByText('-8').length).toBeGreaterThan(0);
    expect(screen.getByRole('img', { name: 'Does not match the ledger' })).toBeInTheDocument();
  });

  it('shows an empty state', async () => {
    setup([]);
    expect(await screen.findByText('No stock movements in this period.')).toBeInTheDocument();
  });

  it('sends the search text and refuses a reversed date range', async () => {
    const urls = setup([row]);
    await screen.findByText('Panadol');
    fireEvent.change(screen.getByLabelText('Search medicine'), { target: { value: 'pana' } });
    await waitFor(() => expect(urls.some((u) => u.includes('q=pana'))).toBe(true));
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2999-01-01' } });
    expect(await screen.findByRole('alert')).toHaveTextContent('start date is after');
  });
});
