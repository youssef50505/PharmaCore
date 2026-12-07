import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

/**
 * A lot with no supplier cannot go back to one without saying which (#1922).
 *
 * Returning it used to empty the row and book nothing, and the confirmation still promised that "supplier balance
 * will be credited" - a balance that was not touched because there was no supplier to touch. The row now asks, and
 * the sentence says what this click writes: the supplier is recorded on the batch, and the credit note is booked
 * against their account.
 */
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const NO_SUPPLIER = { id: 41, medicine_id: 5, batch_number: 'NOSUP', quantity: 4, expiry_date: '2026-01-01', days_left: -300, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', cost_value: 200, unit: 'box', loose_units: 0, supplier_name: '' };
const WITH_SUPPLIER = { ...NO_SUPPLIER, id: 42, batch_number: 'WITHSUP', supplier_name: 'Alpha' };
const SUPPLIERS = [{ id: 7, name_en: 'Alpha', name_ar: 'ألفا' }, { id: 8, name_en: 'Beta', name_ar: 'بيتا' }];

function mount(rows: any[]) {
  const writes: string[] = [];
  const confirms: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') { writes.push(url); return Promise.resolve(json(200, {})); }
    if (url.includes('/api/expirations/suppliers')) return Promise.resolve(json(200, SUPPLIERS));
    if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: rows.length }, buckets: { expired: rows, critical_30: [], warning_90: [], safe: [] } }));
    return Promise.resolve(json(200, []));
  }));
  vi.stubGlobal('confirm', (msg: string) => { confirms.push(msg); return true; });
  render(<AppProvider><ExpirationsPage /></AppProvider>);
  return { writes, confirms };
}

describe('Expirations return with no supplier', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('asks which supplier, sends it, and says the lot records it', async () => {
    const { writes, confirms } = mount([NO_SUPPLIER]);
    const picker = await screen.findByTestId('supplier-pick-41');
    const ret = (await screen.findAllByRole('button')).find((b) => /return/i.test(b.textContent || ''))!;

    // nothing chosen yet: the click sends nothing at all
    fireEvent.click(ret);
    await new Promise((r) => setTimeout(r, 60));
    expect(writes.filter((u) => u.includes('/api/expirations/41/action'))).toHaveLength(0);

    await waitFor(() => expect(picker.querySelectorAll('option').length).toBeGreaterThan(1));
    fireEvent.change(picker, { target: { value: '7' } });
    fireEvent.click(ret);
    await waitFor(() => expect(writes.filter((u) => u.includes('/api/expirations/41/action'))).toHaveLength(1));
    expect(writes[0]).toContain('supplier_id=7');
    expect(confirms.join(' ')).toMatch(/recorded on the batch/i);
    expect(confirms.join(' ')).not.toMatch(/balance will be credited/i);
  });

  it('a lot that already has a supplier keeps the plain sentence and sends no supplier', async () => {
    const { writes, confirms } = mount([WITH_SUPPLIER]);
    await screen.findByText('WITHSUP');  // the row, not the toolbar: the buttons exist before the list does
    expect(screen.queryByTestId('supplier-pick-42')).toBeNull();
    const ret = (await screen.findAllByRole('button')).find((b) => /return/i.test(b.textContent || ''))!;
    fireEvent.click(ret);
    await waitFor(() => expect(writes.filter((u) => u.includes('/api/expirations/42/action'))).toHaveLength(1));
    expect(writes[0]).not.toContain('supplier_id');
    expect(confirms.join(' ')).toMatch(/balance will be credited/i);
  });
});
