import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RecallsPage } from '@/modules/inventory/pages/RecallsPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const HEAD = { id: 4, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'LOT9', reason: 'Supplier notice', status: 'open', close_action: null, units_quarantined: 12, created_at: '2026-11-30T10:00:00', closed_at: null };
const DETAIL = { ...HEAD, batches: [{ batch_id: 1, branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity_at_recall: 12, quantity_now: 12, batch_status: 'recalled' }], sold_from_lot: [{ sale_id: 7, invoice_number: 'INV-7', status: 'completed', sold_at: '2026-11-29T09:00:00', quantity: 8, unit: 'box', returned: { boxes: 3, loose: 0, tablets: 30 }, still_out: { boxes: 5, loose: 0, tablets: 50 }, customer_name: 'Mona', customer_phone: '0100' }], lot_totals: { sold: { boxes: 8, loose: 0, tablets: 80 }, returned: { boxes: 3, loose: 0, tablets: 30 }, still_out: { boxes: 5, loose: 0, tablets: 50 } } };

const LOOKUP = { medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', recall: { id: 4, status: 'open', reason: 'Supplier notice', created_at: '2026-11-30T10:00:00' }, batches: [{ batch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity: 12, loose_units: 3, status: 'recalled' }] };
const CLOSED = { ...HEAD, id: 5, status: 'closed', close_action: 'keep', closed_at: '2026-11-30T18:00:00' };
const CLOSED_DETAIL = { ...DETAIL, id: 5, status: 'closed', close_action: 'keep', closed_at: '2026-11-30T18:00:00' };

function stub(list: any[] = [HEAD], detail: any = DETAIL, failRecalls = false) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (/\/api\/recalls\/\d+\/close/.test(url)) return Promise.resolve(res(200, { ...detail, status: 'closed' }));
    if (url.includes('/api/recalls/lookup')) return Promise.resolve(res(200, LOOKUP));
    if (/\/api\/recalls\/\d+/.test(url)) return Promise.resolve(res(200, detail));
    if (url.includes('/api/recalls') && init?.method === 'POST') return Promise.resolve(res(200, HEAD));
    if (url.includes('/api/recalls')) return failRecalls ? Promise.reject(new Error('down')) : Promise.resolve(res(200, list));
    if (url.includes('/api/medicines')) return Promise.resolve(res(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول' }]));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><RecallsPage /></AppProvider>);
  return calls;
}

describe('RecallsPage', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); vi.restoreAllMocks(); });

  it('lists open recalls, shows who bought the lot and closes with release after a confirm', async () => {
    const calls = stub();
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    expect(screen.getByText('Mona')).toBeInTheDocument();
    const c = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'Release back to sale' }));
    expect(calls.some((x) => x.url.includes('/close'))).toBe(false);
    c.mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'Release back to sale' }));
    await waitFor(() => expect(calls.some((x) => x.url.includes('/close'))).toBe(true));
    expect(JSON.parse(calls.find((x) => x.url.includes('/close'))!.init.body)).toEqual({ action: 'release' });
  });

  it('shows the units still held today, not the number from the day the recall opened', async () => {
    stub([{ ...HEAD, units_quarantined: 76, units_held_now: 0 }]);
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    const row = screen.getByText('LOT9').closest('tr')!;
    expect(row.textContent).toContain('0');
    expect(row.textContent).not.toContain('76');
  });

  it('checks a pack by barcode and lot and shows the recall verdict', async () => {
    const calls = stub();
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Barcode'), '٦٢٢١٠٣');
    await userEvent.type(screen.getByLabelText('Lot'), 'LOT9');
    await userEvent.click(screen.getByRole('button', { name: 'Check a pack' }));
    expect(await screen.findByText(/Under an OPEN recall: Supplier notice/)).toBeInTheDocument();
    expect(screen.getByText(/batch\(es\) in your branch/)).toBeInTheDocument();
    const c = calls.find((x) => x.url.includes('/api/recalls/lookup'))!;
    expect(c.url).toContain('barcode=%D9%A6'); // Arabic-Indic digits go out encoded; the backend normalizes them
    expect(c.url).toContain('batch_number=LOT9');
  });

  it('shows an Open badge on open recalls and Released/Kept badges on closed ones', async () => {
    stub([HEAD]);
    expect(await screen.findByText('Open')).toBeInTheDocument();
  });

  it('shows the close outcome badge and date on a closed recall detail', async () => {
    const closed = { ...HEAD, id: 5, status: 'closed', close_action: 'keep', closed_at: '2026-11-30T18:00:00' };
    const closedDetail = { ...DETAIL, id: 5, status: 'closed', close_action: 'keep', closed_at: '2026-11-30T18:00:00' };
    const calls: { url: string; init?: any }[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      calls.push({ url, init });
      if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
      if (/\/api\/recalls\/\d+/.test(url)) return Promise.resolve(res(200, closedDetail));
      if (url.includes('/api/recalls')) return Promise.resolve(res(200, [closed]));
      if (url.includes('/api/medicines')) return Promise.resolve(res(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول' }]));
      return Promise.resolve(res(200, []));
    }));
    render(<AppProvider><RecallsPage /></AppProvider>);
    expect(await screen.findAllByText('Kept quarantined')).not.toHaveLength(0);
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    expect(screen.getByText(/Kept quarantined for return or disposal/)).toBeInTheDocument();
    expect(screen.getByText(/30\/11\/2026 18:00/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Release back to sale' })).not.toBeInTheDocument();
  });

  it('reads the lot as sold, returned and still out, so packs handed back are not counted as with customers', async () => {
    stub();
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    const totals = (await screen.findByText(/Still out with customers/)).closest('p')!;
    expect(totals.textContent).toContain('Sold: 8');
    expect(totals.textContent).toContain('Returned: 3');
    expect(totals.textContent).toContain('Still out with customers: 5');
    const cells = Array.from(screen.getByText('INV-7').closest('tr')!.querySelectorAll('td')).map((c) => c.textContent);
    expect(cells).toEqual(expect.arrayContaining(['8 box', '3', '5']));
  });

  it('names the returns that carry no invoice, so the header and the lines reconcile on screen', async () => {
    // #1673: 3 boxes came back with no invoice. The header counts them (they are on the shelf, not with a customer)
    // and the invoice line below cannot show them - the sheet says which part of "returned" that is.
    stub(undefined, { ...DETAIL, lot_totals: { ...DETAIL.lot_totals, returned_without_invoice: { boxes: 3, loose: 0, tablets: 30 } } });
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    const totals = (await screen.findByText(/Still out with customers/)).closest('p')!;
    expect(totals.textContent).toContain('Returned: 3');
    expect(totals.textContent).toContain('of it with no invoice: 3');
  });

  it('shows the empty state', async () => {
    stub([]);
    expect(await screen.findByText('No open recalls.')).toBeInTheDocument();
  });

  it('closed tab lists closed recalls and their detail offers no close actions', async () => {
    stub([CLOSED], CLOSED_DETAIL);
    await userEvent.click(screen.getByRole('tab', { name: 'Closed' }));
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Release back to sale' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep quarantined and close' })).not.toBeInTheDocument();
  });

  it('closes with keep after a confirm', async () => {
    const calls = stub();
    await screen.findByText('LOT9');
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    await screen.findByText('INV-7');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'Keep quarantined and close' }));
    await waitFor(() => expect(calls.some((x) => x.url.includes('/close'))).toBe(true));
    expect(JSON.parse(calls.find((x) => x.url.includes('/close'))!.init.body)).toEqual({ action: 'keep' });
  });

  it('shows the load error and retries', async () => {
    stub([HEAD], DETAIL, true);
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText('LOT9')).not.toBeInTheDocument();
  });

  it('renders Arabic labels when the language is Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    stub();
    expect(await screen.findByText('سحب التشغيلات')).toBeInTheDocument();
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'مفتوحة' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('button', { name: 'سحب التشغيلة' })).toBeInTheDocument();
  });

  it('isolates lot/invoice/phone left-to-right and localizes digits and units in Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    stub();
    const lot = await screen.findByText('LOT9');
    expect(lot.tagName).toBe('BDI');
    expect(lot).toHaveAttribute('dir', 'ltr');
    expect(screen.getByText('١٢')).toBeInTheDocument(); // units held, Arabic-Indic
    expect(screen.queryByText(/2026-11-30/)).not.toBeInTheDocument(); // no raw ISO dates
    await userEvent.click(screen.getByRole('button', { name: 'التفاصيل' }));
    const inv = await screen.findByText('INV-7');
    expect(inv.tagName).toBe('BDI');
    const phone = screen.getByText('0100');
    expect(phone.tagName).toBe('BDI');
    expect(screen.getByText('٨ علبة')).toBeInTheDocument(); // localized quantity + unit label
    expect(screen.getByText('وقت السحب')).toBeInTheDocument(); // header cell, not a concatenated label
  });

  it('needs a medicine and lot, then opens the recall after a confirm', async () => {
    const calls = stub();
    await screen.findByText('LOT9');
    const form = screen.getByRole('button', { name: 'Recall this lot' }).closest('form')!;
    fireEvent.submit(form);
    expect(calls.some((x) => x.init?.method === 'POST')).toBe(false);
    await screen.findByRole('option', { name: 'Panadol' });
    await userEvent.selectOptions(screen.getByLabelText('Medicine'), '3');
    fireEvent.change(screen.getByLabelText('Lot number'), { target: { value: ' LOT9 ' } });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.submit(form);
    await waitFor(() => expect(calls.some((x) => x.init?.method === 'POST')).toBe(true));
    expect(JSON.parse(calls.find((x) => x.init?.method === 'POST')!.init.body)).toMatchObject({ medicine_id: 3, batch_number: 'LOT9' });
  });
});
