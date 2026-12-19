import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { StockLedgerPage } from '@/modules/inventory/pages/StockLedgerPage';

/**
 * #1554: at 1024x768 the card's scroller measured 718px against a 947px table, and the last column (أخرى) was cut
 * off at the card edge. The table was `w-full` with no floor, so fourteen columns were squeezed to whatever the card
 * gave them and the numbers wrapped into slivers. The rule for these pages: the table scrolls inside its card, the
 * columns stay readable, and nothing is clipped at the card edge - never a smaller font and never a hidden column.
 */

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const row = { medicine_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: '1', opening: 10, received: 20, sold: -8, customer_returned: 0, supplier_returned: 0, counted: 0, adjusted: 0, disposed: 0, transferred_in: 0, transferred_out: 0, other: 0, closing: 22, on_hand_now: 20, difference: -2 };

function setup() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/inventory/stock-ledger')) {
      return Promise.resolve(res(200, { unit: 'tablet', date_from: '2026-11-01', date_to: '2026-11-30', total: 1, rows: [row], totals: { opening: 10, received: 20, sold: -8, closing: 22, on_hand_now: 20 } }));
    }
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><StockLedgerPage /></AppProvider>);
}

describe('StockLedgerPage responsive card (#1554)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('keeps a readable minimum width so the card scrolls instead of squeezing the columns', async () => {
    setup();
    await screen.findByText('Panadol');
    const table = screen.getByRole('table');
    // a floor on the table is what makes the scroller scroll: without it w-full squeezes 14 columns into 718px
    expect(table.className).toMatch(/min-w-\[\d+px\]/);
    const min = Number((table.className.match(/min-w-\[(\d+)px\]/) || [])[1]);
    expect(min).toBeGreaterThanOrEqual(900);
    expect(table.parentElement?.className).toMatch(/overflow-x-auto/);
  });

  it('does not wrap a number into a sliver', async () => {
    setup();
    await screen.findByText('Panadol');
    const cells = screen.getByRole('table').querySelectorAll('td');
    const numeric = Array.from(cells).filter((c) => /\d/.test(c.textContent || ''));
    expect(numeric.length).toBeGreaterThan(5);
    for (const c of numeric) expect(c.className).toMatch(/whitespace-nowrap/);
  });

  it('shows every column, including the last one, rather than hiding any', async () => {
    setup();
    await screen.findByText('Panadol');
    // the audit's clipped column: the fix is scrolling, never dropping a column
    expect(screen.getByRole('columnheader', { name: 'Other' })).toBeInTheDocument();
    expect(screen.getAllByRole('columnheader')).toHaveLength(14);
  });
});
