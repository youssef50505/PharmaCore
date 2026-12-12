/**
 * The PDF button hands over a document, not the slip.
 *
 * The button used to tell the cashier to pick "Save as PDF" in the print dialog, which prints the thermal slip on
 * whatever paper the dialog has selected. The server builds the receipt as its own PDF; this follows the click to the
 * request the browser makes, because a button wired to the wrong path looks exactly like a working one.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import type { SaleRecord } from '@/shared/types';

const SALE = {
  id: 61, invoice_number: 'INV-2026-1062', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: null, customer_name_en: '', customer_name_ar: '', cashier_id: 1,
  cashier_name_en: 'Dr. Omar', cashier_name_ar: 'د. عمر',
  subtotal: 301, discount_amount: 0, tax_amount: 42.14, total_amount: 343.14,
  total_cost: 200, profit: 100, amount_paid: 999, change_amount: 655.86, payment_method: 'cash',
  status: 'completed', loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '',
  created_at: '2026-12-07T23:35:00Z', items: [],
} as unknown as SaleRecord;

describe('the receipt downloads as a PDF', () => {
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
      createObjectURL: vi.fn(() => { created.push('blob:receipt'); return 'blob:receipt'; }),
      revokeObjectURL: vi.fn(),
    }));
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  });

  it('asks the server for the sale receipt in the screen language', async () => {
    render(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={() => {}} /></AppProvider>);
    await userEvent.click(screen.getByTestId('receipt-download-pdf'));
    await waitFor(() => {
      const asked = fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/pdf'));
      expect(asked.length, 'the button never asked for a document').toBeGreaterThan(0);
      const url = new URL(asked[0], 'http://shop.local');
      expect(url.pathname).toBe('/api/sales/61/receipt/pdf');
      expect(url.searchParams.get('lang')).toBe('ar');
    });
    expect(created.length).toBe(1);
  });
});
