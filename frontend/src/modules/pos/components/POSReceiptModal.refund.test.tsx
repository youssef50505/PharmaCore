/**
 * A refunded invoice's paper says what came back (#1708).
 *
 * The refund line #1708 put on the PDF read `refund_amount` with the sale's own rail, so an insured invoice said the
 * whole 68.00 came back in cash when 34.00 was cash and 34.00 went to the insurer. The on-screen paper - the one the
 * desktop app prints through buildThermalReceiptDocument - carried no refund information at all.
 *
 * These pin the paper's half: the parts come from the return's own stored rails, and the thermal document built from
 * the rendered paper carries the same figures as the PDF and the return voucher.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal, refundParts } from '@/modules/pos/components/POSReceiptModal';
import { buildThermalReceiptDocument } from '@/shared/lib/desktop';

const REFUNDED_INSURED_SALE = {
  id: 61,
  invoice_number: 'INV-2026-1062',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  customer_id: 3,
  customer_name_en: 'Cover Check',
  customer_code: '660144',
  customer_phone: '0116601447',
  customer_address: '12 Nile Street, Cairo',
  cashier_name_en: 'Ahmed',
  cashier_name_ar: 'أحمد',
  payment_method: 'cash',
  status: 'refunded',
  subtotal: 68,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 68,
  amount_paid: 68,
  change_amount: 0,
  wallet_fee: 0,
  created_at: '2026-12-10T11:57:00',
  insurance: {
    company_id: 1,
    company_name_en: 'Q C Insurance',
    company_name_ar: 'تأمين كيو سي',
    coverage_pct: 50,
    company_share: 34,
    customer_share: 34,
  },
  items: [
    {
      id: 125,
      medicine_id: 21,
      medicine_name_en: 'Herbal Shampoo 400ml',
      medicine_name_ar: 'شامبو أعشاب',
      batch_number: 'B2630-M1',
      quantity: 1,
      unit_price: 68,
      line_total: 68,
      sold_unit: 'box',
      sold_quantity: 1,
      sold_unit_price: 68,
    },
  ],
  payments: [{ method: 'cash', amount: 34 }, { method: 'insurance', amount: 34 }],
} as any;

/** The return row as the API stores it: the parts are already split, nothing here is computed. */
const INSURED_RETURN = {
  id: 1,
  sale_id: 61,
  return_number: 'RET-00001',
  refund_amount: 68,
  company_part: 34,
  debt_part: null,
  refund_method: 'cash',
  rails: '{"cash": 34.0}',
  created_at: '2026-12-10T11:58:00',
};

function stubReturns(rows: any[]) {
  vi.stubGlobal('fetch', vi.fn(async (url: any) => {
    if (String(url).includes('/api/returns')) return new Response(JSON.stringify(rows), { status: 200, headers: { 'Content-Type': 'application/json' } });
    return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
}

describe('POSReceiptModal refund line: the paper says what came back', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete (window as any).pharmacoreDesktop;
  });

  afterEach(() => {
    delete (window as any).pharmacoreDesktop;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('names the cash rail and the insurer share from the stored rails', async () => {
    stubReturns([INSURED_RETURN]);
    render(<AppProvider><POSReceiptModal sale={REFUNDED_INSURED_SALE} shop={{}} onClose={() => {}} /></AppProvider>);

    const row = await screen.findByTestId('receipt-refund');
    const text = row.textContent || '';
    expect(text).toContain('Refunded');
    expect(text).toContain('by cash');
    expect(text).toContain('to Q C Insurance');
    // the day it came back, the same fact the PDF's line carries
    expect(text).toContain('10 Dec 2026');
    // the whole refund never reads as cash: that was the defect
    expect(text).not.toMatch(/68\.00 EGP by cash/);
  });

  it('the thermal paper built from this receipt carries the same figures', async () => {
    stubReturns([INSURED_RETURN]);
    render(<AppProvider><POSReceiptModal sale={REFUNDED_INSURED_SALE} shop={{}} onClose={() => {}} /></AppProvider>);
    const row = await screen.findByTestId('receipt-refund');

    const paper = screen.getByTestId('receipt-paper');
    const thermal = buildThermalReceiptDocument(paper.innerHTML, 'en', 80);
    // the row the cashier sees is in the document that goes to the thermal printer, with its own figures
    expect(thermal).toContain('data-testid="receipt-refund"');
    expect(thermal).toContain('Refunded');
    expect(thermal).toContain('EGP 34.00 by cash');
    expect(thermal).toContain('EGP 34.00 to Q C Insurance');
    expect(thermal).not.toMatch(/68\.00 by cash/);
    expect(row.textContent || '').toContain('by cash');
  });

  it('a refund whose parts do not add up says so and prints no completing figure', async () => {
    stubReturns([{ ...INSURED_RETURN, refund_amount: 46, company_part: 0, rails: '{"cash": 20.00}' }]);
    render(<AppProvider><POSReceiptModal sale={{ ...REFUNDED_INSURED_SALE, total_amount: 46, insurance: null }} shop={{}} onClose={() => {}} /></AppProvider>);

    const row = await screen.findByTestId('receipt-refund');
    const text = row.textContent || '';
    expect(text).toContain('by cash');
    expect(text).toContain('not distributed');
    expect(text).not.toContain('26.00');
  });

  it('a completed sale says nothing about a refund, and asks the API nothing', async () => {
    stubReturns([INSURED_RETURN]);
    render(<AppProvider><POSReceiptModal sale={{ ...REFUNDED_INSURED_SALE, status: 'completed', insurance: null }} shop={{}} onClose={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.queryByTestId('receipt-refund')).toBeNull());
    const calls = (globalThis.fetch as any).mock.calls.map((c: any[]) => String(c[0]));
    expect(calls.some((u: string) => u.includes('/api/returns'))).toBe(false);
  });

  it('refundParts reads rails, and falls back to the drawer figure only when no split was stored', () => {
    const withRails = refundParts(INSURED_RETURN, 'Q C Insurance', false);
    expect(withRails.parts).toEqual([
      { amount: 34, label: 'by cash' },
      { amount: 34, label: 'to Q C Insurance' },
    ]);
    expect(withRails.undistributed).toBe(false);

    const legacy = refundParts({ refund_amount: 68, company_part: 34, debt_part: null, refund_method: 'cash', rails: null }, '', false);
    expect(legacy.parts).toEqual([
      { amount: 34, label: 'by cash' },
      { amount: 34, label: 'to the insurer' },
    ]);

    const settled = refundParts({ refund_amount: 50, company_part: 0, debt_part: 20, refund_method: 'cash', rails: '{"cash": 30.0}' }, '', false);
    expect(settled.parts).toEqual([
      { amount: 30, label: 'by cash' },
      { amount: 20, label: 'settled against the balance' },
    ]);
    expect(settled.undistributed).toBe(false);
  });

  it('a row with no refund_amount prints its parts and no fabricated 0.00', async () => {
    stubReturns([{ ...INSURED_RETURN, refund_amount: null }]);
    render(<AppProvider><POSReceiptModal sale={{ ...REFUNDED_INSURED_SALE, insurance: null }} shop={{}} onClose={() => {}} /></AppProvider>);

    const row = await screen.findByTestId('receipt-refund');
    const text = row.textContent || '';
    expect(text).toContain('by cash');
    expect(text).not.toContain('0.00');
    expect(text).not.toContain('not distributed');

    const noTotal = refundParts({ ...INSURED_RETURN, refund_amount: null }, '', false);
    expect(noTotal.refundTotal).toBeNull();
    expect(noTotal.undistributed).toBe(false);
  });
});
