import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

/* A supplier delivered less than ordered. The card printed only the ordered quantity, so an order that arrived short
   read exactly like one nothing had arrived on - the owner could not tell whether 4 of 10 boxes were in the shop or
   none were. The remainder belongs on the card itself, as two numbers and their sum, not only inside the drawer. */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

const partialPo = {
  id: 5, po_number: 'PO-5', supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'partial',
  total_cost: 100, created_at: '2026-11-01T10:00:00',
  items: [
    { id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, quantity_received: 4, quantity_remaining: 6, unit: 'box', unit_cost: 10, line_total: 100 },
    { id: 12, medicine_id: 4, medicine_name_en: 'Augmentin', medicine_name_ar: 'أوجمنتين', quantity_ordered: 5, quantity_received: 5, quantity_remaining: 0, unit: 'box', unit_cost: 20, line_total: 100 },
  ],
};

const untouchedPo = { ...partialPo, id: 6, po_number: 'PO-6', status: 'pending', items: [partialPo.items[0]] };

function stub(lang: string, orders: any[]) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/purchases')) return Promise.resolve(json(200, orders));
    if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }]));
    return Promise.resolve(json(200, []));
  }));
}

describe('a partly received order says what is still open', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('prints received, ordered and open in English', async () => {
    stub('en', [partialPo]);
    const { container } = render(<AppProvider><SuppliersPage /></AppProvider>);
    await screen.findByText('Panadol');
    expect(container.textContent).toContain('Received 4 of 10, 6 open');
    // the line that arrived in full carries no remainder
    expect(container.textContent).not.toContain('Received 5 of 5');
  });

  it('prints them in the same logical order in Arabic', async () => {
    stub('ar', [partialPo]);
    const { container } = render(<AppProvider><SuppliersPage /></AppProvider>);
    await screen.findByText('بنادول');
    expect(container.textContent).toContain('مستلم ٤ من ١٠، فاضل ٦');
  });

  it('marks the order itself, not only the line', async () => {
    stub('en', [partialPo]);
    const { container } = render(<AppProvider><SuppliersPage /></AppProvider>);
    await screen.findByText('Panadol');
    expect(container.textContent).toContain('1 line open');
  });

  it('keeps a partial order visually apart from one nothing arrived on', async () => {
    stub('en', [partialPo]);
    const partial = render(<AppProvider><SuppliersPage /></AppProvider>);
    const partialBadge = (await screen.findAllByText('partial'))[0];
    expect(partialBadge.className).toContain('sky');
    partial.unmount();
    vi.restoreAllMocks();

    stub('en', [untouchedPo]);
    render(<AppProvider><SuppliersPage /></AppProvider>);
    const pendingBadge = (await screen.findAllByText('pending'))[0];
    expect(pendingBadge.className).toContain('amber');
    expect(pendingBadge.className).not.toContain('sky');
  });
});
