import { describe, expect, it } from 'vitest';
import { allocateMoney, computeTotals, PosLine } from '@/modules/pos/lib/posMath';
import { MedicineItem } from '@/shared/types';

/** An exempt line carries no VAT, and the bill still ties: the taxed lines' tax is the whole invoice's tax (#1683). */
const med = (id: number, price: number): MedicineItem => ({
  id,
  name_en: `Med ${id}`,
  name_ar: `دواء ${id}`,
  barcode: String(id),
  selling_price: price,
  cost_price: price / 2,
  strips_per_box: 1,
  tablets_per_strip: 1,
  stock_boxes: 100,
  stock_strips: 0,
  stock_tablets: 0,
} as unknown as MedicineItem);

const line = (id: number, price: number, taxExempt?: boolean): PosLine => ({
  medicine: med(id, price),
  boxes: 1,
  strips: 0,
  tabs: 0,
  discount: 0,
  ...(taxExempt === undefined ? {} : { taxExempt }),
});

const totals = (cart: PosLine[], extra: Partial<Parameters<typeof computeTotals>[1]> = {}) =>
  computeTotals(cart, {
    invoiceDiscount: 0,
    redeemPoints: 0,
    taxRatePct: 14,
    paymentMethod: 'cash',
    amountPaid: '',
    ...extra,
  });

describe('computeTotals with an exempt line', () => {
  it('charges no tax on the exempt line and the full rate on the rest', () => {
    const mixed = totals([line(1, 100), line(2, 50, true)]);
    const taxedOnly = totals([line(1, 100)]);
    expect(mixed.taxAmount).toBe(taxedOnly.taxAmount);
    expect(mixed.taxable).toBe(100);
    // the customer still pays for the exempt line: 150 net + 14 tax
    expect(mixed.totalDue).toBe(164);
  });

  it('keeps the whole basket taxed when nothing is marked', () => {
    const plain = totals([line(1, 100), line(2, 50)]);
    expect(plain.taxable).toBe(150);
    expect(plain.taxAmount).toBe(21);
    expect(plain.totalDue).toBe(171);
  });

  it('splits the invoice discount over the lines before taking the tax', () => {
    // 30 off 200 leaves 170 taxable, and the exempt line's 50 still pays its own way
    const t = totals([line(1, 150), line(2, 50, true)], { invoiceDiscount: 30 });
    expect(t.taxable).toBe(127.5);
    expect(t.taxAmount).toBe(17.85);
    // the exempt line still pays its 50: 200 - 30 + 17.85
    expect(t.totalDue).toBe(187.85);
  });

  it('splits money in whole piasters that add up to the amount', () => {
    const parts = allocateMoney(0.06, [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]);
    expect(parts.reduce((a, b) => a + b, 0)).toBeCloseTo(0.06, 10);
    expect(parts.filter((p) => p === 0.01)).toHaveLength(6);
    expect(parts.every((p) => p >= 0)).toBe(true);
  });
});
