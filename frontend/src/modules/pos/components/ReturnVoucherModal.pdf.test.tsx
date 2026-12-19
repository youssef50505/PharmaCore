/** The return voucher as a document the customer keeps, next to the thermal slip and not instead of it. */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnVoucherModal } from '@/modules/pos/components/ReturnVoucherModal';

const RET = {
  id: 7, return_number: 'RET-00001', sale_id: 61, invoice_number: 'INV-2026-1062', branch_id: 1,
  refund_method: 'cash', refund_amount: 77.52, tax_amount: 9.52, net_amount: 68, reason: 'changed mind',
  created_at: '2026-12-07T23:35:00Z', user_name_en: 'Dr. Omar', user_name_ar: 'د. عمر',
  items: [],
} as any;

describe('the return voucher downloads as a PDF', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  let created: string[];

  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    created = [];
    fetchMock = vi.fn(() => Promise.resolve(new Response('%PDF-1.4', { status: 200, headers: { 'content-type': 'application/pdf' } })));
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('URL', Object.assign(URL, {
      createObjectURL: vi.fn(() => { created.push('blob:return'); return 'blob:return'; }),
      revokeObjectURL: vi.fn(),
    }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  it('asks the server for the return receipt by its own id', async () => {
    render(<AppProvider><ReturnVoucherModal ret={RET} shop={{}} onClose={() => {}} /></AppProvider>);
    await userEvent.click(screen.getByTestId('return-download-pdf'));
    await waitFor(() => {
      const asked = fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/pdf'));
      expect(asked.length, 'the button never asked for a document').toBeGreaterThan(0);
      expect(new URL(asked[0], 'http://shop.local').pathname).toBe('/api/returns/7/receipt/pdf');
    });
    expect(created.length).toBe(1);
  });
});
