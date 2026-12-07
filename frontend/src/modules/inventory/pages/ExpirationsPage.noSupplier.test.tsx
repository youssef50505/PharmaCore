import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

/* Issue #1787: the "return to supplier" button was offered on every batch, including one with no supplier. Pressing it
   emptied the shelf and booked nothing - no credit note, no expense, no entry - and the confirmation promised a
   supplier balance that was never touched. The row now names the supplier, or says there is none and points at the
   disposal that records the loss, and the button is not offered when there is nothing to return to. */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const base = { id: 11, medicine_id: 11, batch_number: 'A-1', quantity: 3, expiry_date: '2026-01-01', days_left: -30, medicine_name_en: 'Aspirin', medicine_name_ar: 'أسبرين', branch_name_en: 'Main', branch_name_ar: 'الرئيسي', cost_value: 225 };
const ORPHAN = { ...base, supplier_name: '' };
const KNOWN = { ...base, id: 12, batch_number: 'A-2', supplier_name: 'Ibnsina' };

function stub(lang: string, rows: any[]) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/expirations')) return Promise.resolve(json(200, { counts: { expired: rows.length }, buckets: { expired: rows, critical_30: [], warning_90: [], safe: [] } }));
    return Promise.resolve(json(200, []));
  }));
}

describe('a batch with no supplier cannot be returned to one', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('says on the row that there is no supplier', async () => {
    stub('en', [ORPHAN]);
    const { container } = render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Aspirin');
    expect(container.textContent).toContain('No supplier');
  });

  it('does not offer the supplier return for it', async () => {
    stub('en', [ORPHAN]);
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Aspirin');
    expect(screen.getByRole('button', { name: /Return/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Dispose/i })).toBeEnabled();
  });

  it('still offers it, with the supplier named, when the batch has one', async () => {
    stub('en', [KNOWN]);
    const { container } = render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Aspirin');
    expect(container.textContent).toContain('Supplier: Ibnsina');
    expect(screen.getByRole('button', { name: /Return/i })).toBeEnabled();
  });

  it('says it in Arabic too', async () => {
    stub('ar', [ORPHAN]);
    const { container } = render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('أسبرين');
    expect(container.textContent).toContain('بدون مورد');
    expect(screen.getByRole('button', { name: 'مرتجع للمورد' })).toBeDisabled();
  });
});
