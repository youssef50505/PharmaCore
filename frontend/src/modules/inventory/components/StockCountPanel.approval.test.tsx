import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { StockCountPanel } from '@/modules/inventory/components/StockCountPanel';
import { json } from '@/test/helpers';

const mkUser = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' });
const WAITING = { id: 9, branch_id: 1, status: 'awaiting_approval', note: 'Shelf B', lines: 3, created_at: '2026-11-30T10:00:00', applied_at: null, approval_reason: 'value', variance_gross_value: 750, review_note: '' };
const OPEN = { id: 7, branch_id: 1, status: 'open', note: 'Shelf A', lines: 1, created_at: '2026-11-30T10:00:00', applied_at: null, approval_reason: '', variance_gross_value: null, review_note: 'Recount aisle 2' };
const DETAIL = { ...OPEN, rows: [{ batch_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: '1', batch_number: 'L1', expiry_date: null, counted_quantity: 1, system_quantity: 5, system_at_scan: 5, variance: -4 }], units_counted: 1, lines_with_variance: 1, variance_units: -4, uncounted_batches: 0 };

function setup(role: string, applyReply: any = { adjusted_count: 1 }) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, mkUser(role)));
    if (url.includes('/approve') || url.includes('/reject')) return Promise.resolve(json(200, { id: 9, status: 'applied' }));
    if (url.includes('/apply')) return Promise.resolve(json(200, applyReply));
    if (url.includes('/api/inventory/counts/7')) return Promise.resolve(json(200, DETAIL));
    if (url.includes('/api/inventory/counts')) return Promise.resolve(json(200, { rows: [WAITING, OPEN], total: 2 }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><StockCountPanel /></AppProvider>);
  return calls;
}

describe('StockCountPanel approval queue', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); vi.spyOn(window, 'confirm').mockReturnValue(true); });

  it('lists counts that wait for approval apart from open ones and shows why', async () => {
    setup('admin');
    const box = await screen.findByTestId('awaiting-approval');
    expect(box).toHaveTextContent('#9');
    expect(box).toHaveTextContent('over the value limit');
    expect(box).not.toHaveTextContent('#7');
    expect(screen.getByText(/Recount aisle 2/)).toBeInTheDocument();
  });

  it('lets an admin approve with a note', async () => {
    const calls = setup('admin');
    await screen.findByTestId('awaiting-approval');
    await userEvent.type(await screen.findByLabelText('Review note'), 'checked');
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/counts/9/approve'))).toBe(true));
    expect(JSON.parse(calls.find((c) => c.url.includes('/approve'))!.init.body)).toEqual({ note: 'checked' });
  });

  it('lets an admin send a count back', async () => {
    const calls = setup('admin');
    await screen.findByTestId('awaiting-approval');
    await userEvent.click(screen.getByRole('button', { name: 'Send back' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/counts/9/reject'))).toBe(true));
  });

  it('shows a non-admin only that the owner must decide, with no approve button', async () => {
    setup('pharmacist');
    const box = await screen.findByTestId('awaiting-approval');
    expect(box).toHaveTextContent('Waiting for the owner');
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  it('tells the counter the count went to the owner when apply is over the limit', async () => {
    const calls = setup('pharmacist', { id: 7, status: 'awaiting_approval', needs_approval: true, gross_value: 750 });
    await userEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Apply the count' }));
    expect(await screen.findByText(/sent to the owner for approval/)).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('/counts/7/apply'))).toBe(true);
    expect(screen.queryByText(/Count applied/)).toBeNull();
  });
});

describe('StockCountPanel quantity entry', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); vi.spyOn(window, 'confirm').mockReturnValue(true); });

  async function openCount() {
    const calls = setup('pharmacist', { adjusted_count: 1 });
    await userEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    await screen.findByText('Panadol');
    return calls;
  }
  const scanBody = (calls: any[]) => JSON.parse(calls.filter((c) => c.url.includes('/scan')).pop()!.init.body);

  it('reads an Arabic quantity and an Arabic-keyboard barcode', async () => {
    const calls = await openCount();
    const q = screen.getByLabelText('Quantity');
    await userEvent.clear(q); await userEvent.type(q, '١٢');
    await userEvent.type(screen.getByLabelText('Barcode'), '٦٢٢١{enter}');
    await waitFor(() => expect(calls.some((c) => c.url.includes('/scan'))).toBe(true));
    expect(scanBody(calls)).toMatchObject({ barcode: '6221', quantity: 12, mode: 'add' });
  });

  it('rejects decimals, negatives and blank without calling the server', async () => {
    const calls = await openCount();
    const q = screen.getByLabelText('Quantity');
    for (const [v, msg] of [['2.5', /whole number/], ['-1', /negative/], ['', /Type the quantity/]] as const) {
      await userEvent.clear(q); if (v) await userEvent.type(q, v);
      await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
      expect(await screen.findByRole('alert')).toHaveTextContent(msg);
    }
    expect(calls.some((c) => c.url.includes('/scan'))).toBe(false);
  });

  it('refuses adding zero but allows setting the count to zero', async () => {
    const calls = await openCount();
    const q = screen.getByLabelText('Quantity');
    await userEvent.clear(q); await userEvent.type(q, '0');
    await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent(/at least 1/);
    expect(calls.some((c) => c.url.includes('/scan'))).toBe(false);
    await userEvent.selectOptions(screen.getByLabelText('Mode'), 'set');
    await userEvent.click(screen.getByRole('button', { name: 'Count it' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/scan'))).toBe(true));
    expect(scanBody(calls)).toMatchObject({ quantity: 0, mode: 'set' });
  });

  it('goes back to 1 after a scan so the next box is not added twice', async () => {
    await openCount();
    const q = screen.getByLabelText('Quantity') as HTMLInputElement;
    await userEvent.clear(q); await userEvent.type(q, '6');
    await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
    await waitFor(() => expect(q.value).toBe('1'));
  });
});
