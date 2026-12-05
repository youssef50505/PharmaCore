/**
 * A movement row the base-unit migration could not classify has no unit, so the ledger leaves it out of its tablet
 * columns and says how many rows it could not place. Without that count the owner sees a difference with no reason.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { StockLedgerPage } from '@/modules/inventory/pages/StockLedgerPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const row = { medicine_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: '1', opening: 0, received: 0, sold: 0, customer_returned: 0, supplier_returned: 0, counted: 0, adjusted: 0, disposed: 0, transferred_in: 0, transferred_out: 0, other: 0, closing: 0, on_hand_now: 300, difference: 300, unknown_unit_rows: 1 };

function setup(unknown: number, lang = 'en') {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/inventory/stock-ledger')) {
      return Promise.resolve(res(200, { unit: 'tablet', unknown_unit_rows: unknown, unknown_unit_row_ids: unknown ? [7] : [], date_from: '2026-11-01', date_to: '2026-11-30', total: 1, rows: [row], totals: { opening: 0, closing: 0, on_hand_now: 300 } }));
    }
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><StockLedgerPage /></AppProvider>);
}

describe('Stock ledger unknown-unit rows', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('says how many rows have no recorded unit', async () => {
    setup(1);
    expect(await screen.findByText('Rows with no recorded unit: 1. They are not counted in the quantities below.')).toBeInTheDocument();
  });

  it('says nothing when every row has a unit', async () => {
    setup(0);
    expect(await screen.findByText('Panadol')).toBeInTheDocument();
    expect(screen.queryByText(/no recorded unit/)).not.toBeInTheDocument();
  });

  it('says it in Arabic too', async () => {
    setup(1, 'ar');
    expect(await screen.findByText(/حركات من غير وحدة مسجلة/)).toBeInTheDocument();
  });
});
