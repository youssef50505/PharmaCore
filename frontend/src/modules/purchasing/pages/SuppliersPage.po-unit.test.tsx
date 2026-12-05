import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

/* A purchase order is placed in boxes: receiving books a batch in boxes and the supplier credit note prices boxes.
   The line printed a bare number, so "10" could be read as ten boxes or ten strips by the person ordering and by
   the supplier reading the order. */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const PO = {
  id: 5, supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'pending',
  total_cost: 100, created_at: '2026-11-01T10:00:00',
  items: [{ id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit: 'box', unit_cost: 10, line_total: 100 }],
};

function stub(lang: string) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
    if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }]));
    return Promise.resolve(json(200, []));
  }));
}

describe('the purchase-order line names its unit', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('says boxes in English', async () => {
    stub('en');
    const { container } = render(<AppProvider><SuppliersPage /></AppProvider>);
    await screen.findByText('Panadol');
    expect(container.textContent).toContain('10 boxes');
  });

  it('says علبة in Arabic', async () => {
    stub('ar');
    const { container } = render(<AppProvider><SuppliersPage /></AppProvider>);
    await screen.findByText('بنادول');
    expect(container.textContent).toContain('١٠ علبة');
  });
});
