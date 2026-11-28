import { describe, expect, it } from 'vitest';
import { MedicineItem } from '@/shared/types';
import { computeTotals, lineGross, lineTabs, splitLineDiscount, unitPrice, unitsFor, maxQty, WALLET_FEE_PCT } from '@/modules/pos/lib/posMath';

// 10 strips x 10 tablets, 100 EGP a box
const med = { id: 5, selling_price: 100, strips_per_box: 10, tablets_per_strip: 10, available_quantity: 4, available_tablets: 405 } as unknown as MedicineItem;
const line = (over: object = {}) => ({ medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0, ...over });

describe('POS unit maths', () => {
  it('prices a box, a strip and a tablet from the box price', () => {
    expect(unitPrice(med, 'box')).toBe(100);
    expect(unitPrice(med, 'strip')).toBe(10);
    expect(unitPrice(med, 'tablet')).toBe(1);
  });
  it('rounds a unit price to the piaster', () => {
    const m = { ...med, selling_price: 10, strips_per_box: 3, tablets_per_strip: 1 } as unknown as MedicineItem;
    expect(unitPrice(m, 'strip')).toBe(3.33);
  });
  it('counts tablets and the gross of a mixed line', () => {
    const l = line({ boxes: 1, strips: 2, tabs: 3 });
    expect(lineTabs(l)).toBe(123);
    expect(lineGross(l)).toBe(123);
  });
  it('offers only the units the medicine really has', () => {
    expect(unitsFor(med)).toEqual(['box', 'strip', 'tablet']);
    expect(unitsFor({ ...med, strips_per_box: 1, tablets_per_strip: 1 } as unknown as MedicineItem)).toEqual(['box']);
  });
  it('limits quantity by the unit', () => {
    expect(maxQty(med, 'box')).toBe(4);
    expect(maxQty(med, 'strip')).toBe(40);
    expect(maxQty(med, 'tablet')).toBe(405);
  });
});

describe('computeTotals', () => {
  const base = { invoiceDiscount: 0, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap: 10 };
  it('an empty cart owes nothing and is not underpaid', () => {
    const t = computeTotals([], base);
    expect(t.amountDue).toBe(0);
    expect(t.hasCart).toBe(false);
    expect(t.underpaid).toBe(false);
  });
  it('applies line, invoice and loyalty discounts and defaults the paid amount to the amount due', () => {
    const t = computeTotals([line({ discount: 10 })], { ...base, invoiceDiscount: 5, redeemPoints: 4 });
    expect(t.grossSubtotal).toBe(100);
    expect(t.totalDue).toBe(83); // 100 - 10 - 5 - 4*0.5
    expect(t.paidNum).toBe(83);
    expect(t.changeDue).toBe(0);
  });
  it('flags a discount over the role cap', () => {
    expect(computeTotals([line({ discount: 11 })], base).overCap).toBe(true);
    expect(computeTotals([line({ discount: 10 })], base).overCap).toBe(false);
  });
  it('flags invoice discount plus loyalty above the net total', () => {
    expect(computeTotals([line()], { ...base, invoiceDiscount: 99, redeemPoints: 4 }).overSubtotal).toBe(true);
  });
  it('adds the wallet fee on the amount due', () => {
    const t = computeTotals([line()], { ...base, paymentMethod: 'wallet' });
    expect(WALLET_FEE_PCT).toBe(1);
    expect(t.walletFee).toBe(1);
    expect(t.amountDue).toBe(101);
  });
  it('reports change and underpayment', () => {
    expect(computeTotals([line()], { ...base, amountPaid: '150' }).changeDue).toBe(50);
    const u = computeTotals([line()], { ...base, amountPaid: '90' });
    expect(u.underpaid).toBe(true);
    expect(u.diff).toBe(-10);
  });
});

describe('splitLineDiscount', () => {
  it('splits a line discount across unit rows by value and the parts add up exactly', () => {
    const rows = splitLineDiscount(line({ boxes: 1, strips: 3, tabs: 0, discount: 10 }));
    expect(rows.map((r) => r.unit)).toEqual(['box', 'strip']);
    expect(rows.reduce((a, r) => a + r.discount_amount, 0)).toBeCloseTo(10, 2);
    expect(rows[0].quantity).toBe(1);
    expect(rows[1].quantity).toBe(3);
  });
  it('skips units with no quantity and never discounts more than the row is worth', () => {
    const rows = splitLineDiscount(line({ boxes: 0, strips: 0, tabs: 2, discount: 50 }));
    expect(rows).toEqual([{ medicine_id: 5, quantity: 2, discount_amount: 2, unit: 'tablet' }]);
  });
});
