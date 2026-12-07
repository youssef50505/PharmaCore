import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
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
    if (url.includes('/api/inventory/stock-ledger')) return Promise.resolve(res(200, { unit: 'tablet', date_from: '2026-11-01', date_to: '2026-11-30', total: rows.length, rows, totals: { opening: 10, received: 20, sold: -8, closing: 22, on_hand_now: 20 } }));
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

  it('labels every column with the unit the API says the ledger counts in', async () => {
    setup([row]);
    await screen.findByText('Panadol');
    // the API says tablets, so the screen must say tablets: a number read as boxes is a box counted wrong
    for (const h of ['Opening (tablets)', 'Closing (tablets)', 'On hand now (tablets)']) expect(screen.getByText(h)).toBeInTheDocument();
    expect(screen.getByText('Every quantity on this page is in tablets, the smallest sellable unit.')).toBeInTheDocument();
  });

  it('does not claim tablets when the API does not say so', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (url.includes('/api/inventory/stock-ledger')) return Promise.resolve(res(200, { date_from: '2026-11-01', date_to: '2026-11-30', total: 1, rows: [row], totals: {} }));
      return Promise.resolve(res(200, []));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    await screen.findByText('Panadol');
    expect(screen.getByText('Opening (units)')).toBeInTheDocument();
    expect(screen.queryByText('Opening (tablets)')).toBeNull();
  });

  it('shows an empty state', async () => {
    setup([]);
    expect(await screen.findByText('No stock movements in this period.')).toBeInTheDocument();
  });

  it('shows the totals row from the report totals', async () => {
    setup([row]);
    await screen.findByText('Panadol');
    const footer = screen.getByText('Totals').closest('tr')!;
    const cells = within(footer).getAllByRole('cell').map((c) => c.textContent);
    expect(cells).toEqual(['Totals', '10', '20', '-8', '', '', '', '', '', '', '', '', '22', '20']);
  });

  it('pages with Next and Previous through offset parameters', async () => {
    const urls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      urls.push(url);
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (url.includes('/api/inventory/stock-ledger')) return Promise.resolve(res(200, { unit: 'tablet', date_from: '2026-11-01', date_to: '2026-11-30', total: 120, rows: [row], totals: {} }));
      return Promise.resolve(res(200, []));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    await screen.findByText('Panadol');
    const prev = screen.getByRole('button', { name: 'Previous' });
    const next = screen.getByRole('button', { name: 'Next' });
    expect(prev).toBeDisabled();
    fireEvent.click(next);
    await waitFor(() => expect(urls.some((u) => u.includes('offset=50'))).toBe(true));
    expect(prev).toBeEnabled();
    fireEvent.click(prev);
    await waitFor(() => expect(urls.filter((u) => u.includes('offset=0')).length).toBeGreaterThan(1));
  });

  it('shows the load error and recovers on retry', async () => {
    let failed = false;
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (url.includes('/api/inventory/stock-ledger')) {
        if (!failed) { failed = true; return Promise.reject(new Error('down')); }
        return Promise.resolve(res(200, { date_from: '2026-11-01', date_to: '2026-11-30', total: 1, rows: [row], totals: {} }));
      }
      return Promise.resolve(res(200, []));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    expect(await screen.findByText('Could not load the data. Try again.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Panadol')).toBeInTheDocument();
  });

  it('shows a loading skeleton while the report is in flight', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (url.includes('/api/inventory/stock-ledger')) return new Promise(() => {});
      return Promise.resolve(res(200, []));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    expect(await screen.findByRole('status', { name: 'Loading stock ledger' })).toBeInTheDocument();
  });

  it('does not flag a row whose shelf matches the ledger', async () => {
    setup([{ ...row, on_hand_now: 22, difference: 0 }]);
    await screen.findByText('Panadol');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  it('keeps the mismatch legend off a ledger whose rows all match the shelf', async () => {
    setup([{ ...row, on_hand_now: 22, difference: 0 }, { ...row, medicine_id: 2, medicine_name_en: 'Brufen', on_hand_now: 5, closing: 5, difference: 0 }]);
    await screen.findByText('Panadol');
    expect(screen.queryByText(/does not match what is on the shelf now/)).not.toBeInTheDocument();
  });

  it('shows the mismatch legend as soon as one row differs', async () => {
    setup([{ ...row, on_hand_now: 22, difference: 0 }, { ...row, medicine_id: 2, medicine_name_en: 'Brufen', on_hand_now: 5, closing: 4, difference: -1 }]);
    await screen.findByText('Panadol');
    expect(screen.getByText(/does not match what is on the shelf now/)).toBeInTheDocument();
  });

  it('renders Arabic labels when the language is Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup([row]);
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    expect(screen.getByText('كارت الصنف')).toBeInTheDocument();
    expect(screen.getByText('مستلم')).toBeInTheDocument();
    expect(screen.getAllByText('+٢٠').length).toBeGreaterThan(0);  // signed quantities stay LTR inside <bdi>, digits localized
    expect(screen.getAllByText(/^\u061c?-٨$/).length).toBeGreaterThan(0);
  });

  it('sends the search text and refuses a reversed date range', async () => {
    const urls = setup([row]);
    await screen.findByText('Panadol');
    fireEvent.change(screen.getByLabelText('Search medicine'), { target: { value: 'pana' } });
    await waitFor(() => expect(urls.some((u) => u.includes('q=pana'))).toBe(true));
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2999-01-01' } });
    expect(await screen.findByRole('alert')).toHaveTextContent('start date is after');
  });

  it('never claims the period is empty while pages remain (stale offset)', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (url.includes('/api/inventory/stock-ledger')) return Promise.resolve(res(200, { date_from: '2026-11-01', date_to: '2026-11-30', total: 60, rows: [], totals: { opening: 10, closing: 22 } }));
      return Promise.resolve(res(200, []));
    }));
    render(<AppProvider><StockLedgerPage /></AppProvider>);
    await screen.findByText('60 medicines');
    expect(screen.queryByText('No stock movements in this period.')).not.toBeInTheDocument();
  });

  it('renders totals, mismatch flag and pagination in Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup([row]);
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    expect(screen.getByText('الإجمالي')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'مش مطابق للكارت' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'التالي' })).toBeInTheDocument();
  });

  it('formats quantities with Arabic-Indic digits and isolates signs in Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup([row]);
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    expect(screen.getAllByText('+٢٠').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/^\u061c?-٨$/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('٢٢').length).toBeGreaterThan(0);
    for (const el of screen.getAllByText(/^\u061c?-٨$/)) expect(el.tagName).toBe('BDI');
    expect(screen.getByText('١ دواء')).toBeInTheDocument();
  });

  it('uses Western digits and singular count in English', async () => {
    setup([row]);
    expect(await screen.findByText('1 medicine')).toBeInTheDocument();
  });
});
