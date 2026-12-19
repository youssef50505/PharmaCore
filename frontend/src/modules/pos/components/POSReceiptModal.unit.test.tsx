import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { SaleRecord } from '@/shared/types';

/* The invoice line has to name the unit the pharmacy sold.
   "5 × 20.00" is 5 of what: boxes, strips or tablets? A box of 20 and a strip of 10 are different amounts of medicine
   for the same number, so a line that prints only the count leaves the customer and the insurer reading a contract
   they cannot check. The return voucher already names all three; the sale receipt named tablets and strips but printed
   a bare multiplication sign for a box. */

const SALE = {
  id: 1, invoice_number: 'INV-1', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: null, customer_name_en: '', customer_name_ar: '', cashier_id: 1, cashier_name_en: 'O', cashier_name_ar: 'ع',
  subtotal: 300, discount_amount: 0, tax_amount: 0, total_amount: 300, total_cost: 150, profit: 150,
  amount_paid: 300, change_amount: 0,
  payment_method: 'cash', status: 'completed', loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '',
  created_at: '2026-11-27T12:00:00Z',
  items: [
    { id: 1, medicine_id: 1, medicine_name_en: 'Augmentin', medicine_name_ar: 'أوجمنتين', batch_number: 'B1', quantity: 2, unit: 'box', unit_price: 50, unit_cost: 25, discount_amount: 0, line_total: 100 },
    { id: 2, medicine_id: 2, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'B2', quantity: 3, unit: 'strip', unit_price: 40, unit_cost: 20, discount_amount: 0, line_total: 120 },
    { id: 3, medicine_id: 3, medicine_name_en: 'Flagyl', medicine_name_ar: 'فلاجيل', batch_number: 'B3', quantity: 4, unit: 'tablet', unit_price: 20, unit_cost: 10, discount_amount: 0, line_total: 80 },
    // one strip of Panadol: the line is stored as its 12 tablets, and sold as one strip at 18.25
    { id: 4, medicine_id: 4, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'QC-CAT-1', quantity: 12, unit: 'tablet', unit_price: 1.5208, unit_cost: 0.9, discount_amount: 0, line_total: 18.25, sold_unit: 'strip', sold_quantity: 1, sold_unit_price: 18.25 },
  ],
} as unknown as SaleRecord;

function receiptText(): string {
  const { container } = render(
    <AppProvider>
      <POSReceiptModal sale={SALE} shop={{}} onClose={() => {}} />
    </AppProvider>
  );
  return container.textContent || '';
}

describe('sale receipt names the unit on every line', () => {
  beforeEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

  it('names a box, a strip and a tablet in English', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const text = receiptText();
    expect(text).toContain('box');
    expect(text).toContain('strips');
    expect(text).toContain('tablets');
  });

  it('names a box, a strip and a tablet in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const text = receiptText();
    expect(text).toContain('علبة');
    expect(text).toContain('شريط');
    expect(text).toContain('قرص');
  });
});

describe('the receipt prints the unit the cashier rang', () => {
  beforeEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

  it('prints one strip with its 12 tablets, not 12 tablets at the tablet price', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const text = receiptText();
    expect(text).toMatch(/1 strip \(12 tablets\)/);
    // the printed price is the strip's, so the row multiplies out to its own total
    expect((text.match(/18\.25/g) || []).length).toBeGreaterThanOrEqual(2);
    expect(text).not.toMatch(/12 tablets × 1\.52/);
  });

  it('names the strip and its tablets in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const text = receiptText();
    expect(text).toContain('شريط');
    expect(text).toContain('قرص');
  });
});
