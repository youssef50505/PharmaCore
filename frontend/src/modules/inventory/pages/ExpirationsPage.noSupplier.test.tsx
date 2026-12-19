import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
// #1787: the server now says, per lot, whether there is a supplier to credit. A lot with none (catalogue opening
// stock, a branch transfer) cannot go back to a supplier, so the page must not offer the button at all.
const NO_SUPPLIER = { id: 11, medicine_id: 5, batch_number: 'NOSUP', quantity: 5, expiry_date: '2026-01-01', days_to_expiry: -300, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', name_en: 'Panadol', name_ar: 'بنادول', value: 225, supplier_name: '', supplier_id: null };
const WITH_SUPPLIER = { id: 12, medicine_id: 6, batch_number: 'WITHSUP', quantity: 2, expiry_date: '2026-01-01', days_to_expiry: -300, medicine_name_en: 'Brufen', medicine_name_ar: 'بروفين', name_en: 'Brufen', name_ar: 'بروفين', value: 90, supplier_name: 'Nile Pharma', supplier_id: 7 };

describe('Expirations: a lot with no supplier (#1787)', () => {
  let writes: string[];
  beforeEach(() => {
    writes = [];
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.stubGlobal('confirm', () => true);
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (method !== 'GET') { writes.push(url); return Promise.resolve(json(200, {})); }
      if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: 2 }, buckets: { expired: [NO_SUPPLIER, WITH_SUPPLIER], critical_30: [], warning_90: [], safe: [] } }));
      return Promise.resolve(json(200, []));
    }));
  });

  it('the return button is off for the lot with no supplier and on for the one that has one', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    const returns = await screen.findAllByRole('button', { name: /return/i });
    expect(returns).toHaveLength(2);
    expect(returns[0]).toBeDisabled();
    expect(returns[1]).not.toBeDisabled();
  });

  it('a disabled return writes nothing, and the row with a supplier still returns', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    const returns = await screen.findAllByRole('button', { name: /return/i });
    fireEvent.click(returns[0]);
    await new Promise((r) => setTimeout(r, 60));
    expect(writes.filter((u) => u.includes('/action'))).toHaveLength(0);
    fireEvent.click(returns[1]);
    await new Promise((r) => setTimeout(r, 60));
    expect(writes.filter((u) => u.includes('/api/expirations/12/action'))).toHaveLength(1);
  });
});
