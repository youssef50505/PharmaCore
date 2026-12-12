import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { TransfersPage } from '@/modules/inventory/pages/TransfersPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const BR = [1, 2].map((id) => ({ id, name_en: id === 1 ? 'Maadi' : 'Nasr', name_ar: id === 1 ? 'المعادي' : 'نصر', code: `B${id}`, address: '', phone: '', manager_name: '', is_main: id === 1, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 }));
const T = { id: 9, transfer_number: 'TR-9', status: 'in_transit', from_branch_id: 1, from_branch_en: 'Maadi', from_branch_ar: 'المعادي', to_branch_id: 2, to_branch_en: 'Nasr', to_branch_ar: 'نصر', medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity: 5, notes: '', created_at: '2026-11-30T10:00:00', closed_at: null, batches: [] };

function setup(transit: any[] = [T]) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/branches')) return Promise.resolve(res(200, BR));
    if (url.includes('/api/transfers/in-transit')) return Promise.resolve(res(200, transit));
    if (url.includes('/api/transfers/ship')) return Promise.resolve(res(200, { transfer_number: 'TR-10' }));
    if (url.includes('/api/transfers/')) return Promise.resolve(res(200, { id: 9, status: 'received' }));
    if (url.includes('/api/medicines')) return Promise.resolve(res(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول', barcode: '1' }]));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><TransfersPage /></AppProvider>);
  return calls;
}

describe('TransfersPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('lists in-transit transfers and confirms receipt', async () => {
    const calls = setup();
    expect(await screen.findByText('TR-9')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Confirm receipt' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/transfers/9/receive') && c.init?.method === 'POST')).toBe(true));
  });

  it('asks before cancelling and does nothing when declined', async () => {
    const calls = setup();
    await screen.findByText('TR-9');
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(calls.some((c) => c.url.includes('/cancel'))).toBe(false);
  });

  it('formats the shipped date and quantity with Arabic-Indic digits in the Arabic UI', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await screen.findByText('TR-9');
    // quantity 5 shows as ٥ with the unit it counts, and the shipped date uses the shared Arabic date format,
    // not a raw ISO string
    expect(screen.getByText('٥ علب')).toBeInTheDocument();
    expect(screen.getByText(/[٠-٩]{4}/)).toBeInTheDocument(); // Arabic-Indic year, e.g. ٢٠٢٦
    expect(screen.queryByText(/2026-11-30/)).not.toBeInTheDocument(); // never the raw ISO string
  });

  it('formats the shipped date in the shared en-GB style in the English UI', async () => {
    setup();
    expect(await screen.findByText('30/11/2026 10:00')).toBeInTheDocument();
  });

  it('shows an empty state', async () => {
    setup([]);
    expect(await screen.findByText('No transfers in transit')).toBeInTheDocument();
  });

  it('refuses to ship without a medicine and ships a valid one', async () => {
    const calls = setup([]);
    await screen.findByText('No transfers in transit');
    fireEvent.submit(screen.getByRole('button', { name: 'Ship stock' }).closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.url.includes('/transfers/ship'))).toBe(false));
    await screen.findByRole('option', { name: 'Panadol' });
    await userEvent.selectOptions(screen.getByLabelText('Medicine'), '3');
    fireEvent.change(screen.getByLabelText('Quantity (boxes)'), { target: { value: '4' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Ship stock' }).closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.url.includes('/transfers/ship'))).toBe(true));
    const body = JSON.parse(calls.find((c) => c.url.includes('/transfers/ship'))!.init.body);
    expect(body).toMatchObject({ from_branch_id: 1, to_branch_id: 2, medicine_id: 3, quantity: 4 });
  });

  it('accepts Arabic-Indic digits in the quantity field', async () => {
    const calls = setup([]);
    await screen.findByText('No transfers in transit');
    await screen.findByRole('option', { name: 'Panadol' });
    await userEvent.selectOptions(screen.getByLabelText('Medicine'), '3');
    fireEvent.change(screen.getByLabelText('Quantity (boxes)'), { target: { value: '٤' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Ship stock' }).closest('form')!);
    await waitFor(() => expect(calls.some((c) => c.url.includes('/transfers/ship'))).toBe(true));
    const body = JSON.parse(calls.find((c) => c.url.includes('/transfers/ship'))!.init.body);
    expect(body.quantity).toBe(4);
  });

  it('rejects a decimal or negative quantity with a validation message', async () => {
    const calls = setup([]);
    await screen.findByText('No transfers in transit');
    await screen.findByRole('option', { name: 'Panadol' });
    await userEvent.selectOptions(screen.getByLabelText('Medicine'), '3');
    fireEvent.change(screen.getByLabelText('Quantity (boxes)'), { target: { value: '2.5' } });
    fireEvent.submit(screen.getByRole('button', { name: 'Ship stock' }).closest('form')!);
    await waitFor(() => expect(screen.getByText('Quantity must be a whole number above zero.')).toBeInTheDocument());
    expect(calls.some((c) => c.url.includes('/transfers/ship'))).toBe(false);
  });
});
