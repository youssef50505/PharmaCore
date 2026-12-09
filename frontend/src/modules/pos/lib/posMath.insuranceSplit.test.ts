import { describe, expect, it } from 'vitest';
import { computeTotals, type PosLine } from '@/modules/pos/lib/posMath';
import type { MedicineItem } from '@/shared/types';

// The money combination a cashier meets on a real bill: an insurance cover, a split tender and the
// wallet fee that rides on the wallet legs only. Each figure below is computed by hand from the shelf
// price, so a change in the order of the operations shows up here.
//
// 2 boxes at 100.00 = 200.00, 3 strips at 10.00 = 30.00, 4 tablets at 1.00 = 4.00 -> gross 234.00
// invoice discount 19.00 -> taxable 215.00, tax 14% = 30.10, so the bill is 245.10.
const MED = {
  id: 5, name_en: 'Panadol', name_ar: 'بنادول', selling_price: 100,
  strips_per_box: 10, tablets_per_strip: 10, available_quantity: 50, available_tablets: 5000,
  tax_treatment: 'shop',
} as unknown as MedicineItem;

const CART: PosLine[] = [{ medicine: MED, boxes: 2, strips: 3, tabs: 4, discount: 0 }];
const base = { invoiceDiscount: 19, redeemPoints: 0, amountPaid: '', cap: 10, taxRatePct: 14 } as const;

describe('insurance, split tender and the wallet fee together', () => {
  it('charges the fee on the customer share of the taxed total, not the whole invoice', () => {
    // 234.00 - 19.00 = 215.00 net, +14% tax 30.10 = 245.10 due; the insurer covers 145.10
    const t = computeTotals(CART, { ...base, paymentMethod: 'wallet', insuranceShare: 145.1 });
    expect(t.taxable).toBe(215);
    expect(t.taxAmount).toBe(30.1);
    expect(t.totalDue).toBe(245.1);
    // the customer pays 100.00, and the 1% fee is on that 100.00 -> 1.00
    expect(t.walletFee).toBe(1);
    expect(t.amountDue).toBe(101);
  });

  it('never charges the fee on more than the wallet legs settle', () => {
    // cash 60.00 + wallet 40.00 against a 100.00 customer share: the fee rides on the wallet's 40.00
    // the till hands the legs total in as the paid amount while a split is open
    const t = computeTotals(CART, {
      ...base, paymentMethod: 'cash', insuranceShare: 145.1, splitWallet: 40, splitOther: 60, amountPaid: '100',
    });
    expect(t.amountDue).toBe(100.4);
    // the cashier typed 100.00, so 0.40 is still owed and the sale is not allowed to complete
    expect(t.underpaid).toBe(true);
    expect(t.diff).toBe(-0.4);
  });

  it('charges no fee when every leg is cash', () => {
    const t = computeTotals(CART, {
      ...base, paymentMethod: 'cash', insuranceShare: 145.1, splitWallet: 0, splitOther: 100,
    });
    expect(t.walletFee).toBe(0);
    expect(t.amountDue).toBe(100);
    expect(t.underpaid).toBe(false);
  });

  it('asks the customer for nothing when the cover is the whole bill', () => {
    const t = computeTotals(CART, { ...base, paymentMethod: 'wallet', insuranceShare: 245.1 });
    expect(t.amountDue).toBe(0);
    expect(t.walletFee).toBe(0);
  });

  it('rounds the fee half up the way the server does', () => {
    // a customer share of 10.05 at 10% is 1.01 on the server, not 1.00
    const t = computeTotals(CART, {
      ...base, paymentMethod: 'wallet', insuranceShare: 235.05, walletFeePct: 10,
    });
    expect(t.totalDue).toBe(245.1);
    expect(t.amountDue - t.walletFee).toBe(10.05);
    expect(t.walletFee).toBe(1.01);
  });
});
