import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RecallsPage } from '@/modules/inventory/pages/RecallsPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const HEAD = { id: 4, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'LOT9', reason: 'Supplier notice', status: 'open', close_action: null, units_quarantined: 12, created_at: '2026-11-30T10:00:00', closed_at: null };
const DETAIL = { ...HEAD, batches: [{ batch_id: 1, branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity_at_recall: 12, quantity_now: 12, batch_status: 'recalled' }], sold_from_lot: [{ sale_id: 7, invoice_number: 'INV-7', status: 'completed', sold_at: '2026-11-29T09:00:00', quantity: 2, unit: 'box', customer_name: 'Mona', customer_phone: '0100' }] };

function stub(list: any[] = [HEAD]) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/recalls/4/close')) return Promise.resolve(res(200, { ...HEAD, status: 'closed' }));
    if (url.includes('/api/recalls/4')) return Promise.resolve(res(200, DETAIL));
    if (url.includes('/api/recalls') && init?.method === 'POST') return Promise.resolve(res(200, HEAD));
    if (url.includes('/api/recalls')) return Promise.resolve(res(200, list));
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

  it('shows the empty state', async () => {
    stub([]);
    expect(await screen.findByText('No open recalls.')).toBeInTheDocument();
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
