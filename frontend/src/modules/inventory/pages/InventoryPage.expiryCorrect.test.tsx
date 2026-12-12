/**
 * Correcting a batch's expiry from the batch row.
 *
 * The expiry decides whether the boxes may be sold, and the correction route exists because a typo in it used to be
 * permanent. The row offers it where the server can act on it (active and expired stock), the dialog sends only the
 * date, and a refusal comes back as the server's own message - the screen does not invent a second wording.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Person', full_name_ar: 'شخص', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const row = (over: Record<string, any> = {}) => ({
  id: 1, medicine_id: 101, branch_id: 1, batch_number: 'B1', quantity: 2, loose_units: 0, units_per_box: 10,
  purchase_price: 100, selling_price: 150, cost_value: 200, expiry_date: '2027-01-01', days_left: 30, status: 'active',
  medicine_name_en: 'Med 1', medicine_name_ar: 'دواء 1', branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  ...over,
});

const mount = (batchRow: Record<string, any>, lang: 'en' | 'ar' = 'en', patchAnswer?: Response) => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines/batches/') && (init?.method || 'GET').toUpperCase() === 'PATCH') {
      return Promise.resolve(patchAnswer || json(200, {
        id: batchRow.id, expiry_date: '2026-12-31', previous_expiry_date: batchRow.expiry_date, status: 'active', changed: true,
      }));
    }
    if (url.includes('/api/inventory/overview')) {
      return Promise.resolve(json(200, {
        valuation: { total_active_units: 2, total_active_units_unit: 'box_equivalent', total_batches: 1, retail_value: 300 },
        batches: [batchRow], batches_total: 1, reorder_suggestions: [], movements: [],
      }));
    }
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<AppProvider><InventoryPage /></AppProvider>);
  return fetchMock;
};

const openDialog = async () => {
  const button = await screen.findByRole('button', { name: /Correct the expiry of batch B1/i });
  fireEvent.click(button);
  return screen.getByLabelText('Expiry date') as HTMLInputElement;
};

describe('InventoryPage batch expiry correction', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('offers the correction on an active batch and sends only the new date', async () => {
    const fetchMock = mount(row());
    const input = await openDialog();
    // the one date field prints the product's format, not the browser's: dd/mm/yyyy
    expect(input.value).toBe('01/01/2027');

    fireEvent.change(input, { target: { value: '2026-12-31' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([url, init]) => String(url).includes('/api/medicines/batches/1') && (init?.method || '').toUpperCase() === 'PATCH');
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call as any)[1].body))).toEqual({ expiry_date: '2026-12-31' });
    });
    // the shelf is re-read so the row shows the new date and status
    await waitFor(() => {
      const overviews = fetchMock.mock.calls.filter(([url]) => String(url).includes('/api/inventory/overview'));
      expect(overviews.length).toBeGreaterThan(1);
    });
  });

  it('keeps the dialog open and shows the server refusal word for word', async () => {
    const detail = 'This batch is disposed, returned or under recall; its expiry cannot be changed.';
    mount(row(), 'en', json(400, { detail, code: 'batch_not_editable' }));
    const input = await openDialog();
    fireEvent.change(input, { target: { value: '2028-01-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain(detail);
    expect(screen.getByLabelText('Expiry date')).toBeTruthy();
  });

  it('offers it on an expired batch too - a box found on the shelf is the discovery, not the error', async () => {
    mount(row({ status: 'expired', expiry_date: '2026-11-01', days_left: -35 }));
    expect(await screen.findByRole('button', { name: /Correct the expiry of batch B1/i })).toBeTruthy();
  });

  it('does not offer it on stock that is off the shelf', async () => {
    mount(row({ status: 'disposed' }));
    await screen.findByText('Med 1');
    expect(screen.queryByRole('button', { name: /Correct the expiry of batch B1/i })).toBeNull();
  });

  it('saves nothing while the date is unchanged', async () => {
    const fetchMock = mount(row());
    await openDialog();
    const save = screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.click(save);
    expect(fetchMock.mock.calls.some(([, init]) => (init?.method || '').toUpperCase() === 'PATCH')).toBe(false);
  });
});
