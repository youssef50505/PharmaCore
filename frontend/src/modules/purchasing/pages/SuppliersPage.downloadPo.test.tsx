import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';
import { json } from '@/test/helpers';

/* The order is the only document a supplier receives, and the screen's only way to hand it over is this button.
   A button wired to the wrong path downloads nothing while looking like it worked, so the test follows the click to
   the request the browser actually makes. */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const PO = {
  id: 5, supplier_id: 7, supplier_name_en: 'Ibnsina', supplier_name_ar: 'ابن سينا', status: 'pending',
  po_number: 'PO-2026-1005', total_cost: 100, total_amount: 100, created_at: '2026-11-01T10:00:00',
  items: [{ id: 11, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit: 'box', unit_cost: 10, line_total: 100 }],
};

describe('the order downloads from the screen', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  let created: string[];

  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    created = [];
    fetchMock = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/purchases')) return Promise.resolve(json(200, [PO]));
      if (url.includes('/api/suppliers')) return Promise.resolve(json(200, [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }]));
      return Promise.resolve(json(200, []));
    });
    vi.stubGlobal('fetch', fetchMock);
    // the browser API a download needs, and the anchor click that would leave the test page
    vi.stubGlobal('URL', Object.assign(URL, {
      createObjectURL: vi.fn((b: Blob) => { created.push('blob:order'); return 'blob:order'; }),
      revokeObjectURL: vi.fn(),
    }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  it('asks for the order PDF in the language the screen is in', async () => {
    render(<AppProvider><SuppliersPage /></AppProvider>);
    const button = await screen.findByRole('button', { name: /Download PO/i });
    await userEvent.click(button);
    await waitFor(() => {
      const asked = fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/pdf'));
      expect(asked.length, 'the button never asked for a document').toBeGreaterThan(0);
      // the whole path, not a prefix: `/pdfx` and `/pdf/` both contain `/pdf`, and both download nothing
      const url = new URL(asked[0], 'http://shop.local');
      expect(url.pathname).toBe('/api/purchases/5/pdf');
      expect(url.searchParams.get('lang')).toBe('en');
    });
    // and the answer really reached the browser as a download, not just a request
    expect(created.length).toBe(1);
  });
});
