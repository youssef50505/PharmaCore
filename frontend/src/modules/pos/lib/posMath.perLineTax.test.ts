import { describe, expect, it } from 'vitest';
import { MedicineItem } from '@/shared/types';
import { computeTotals, PosLine, TotalsInput } from '@/modules/pos/lib/posMath';

// #2163: the till prices a cart line by line, the same way the server does. An exempt line carries none of the shop
// rate, and the invoice discount is spread over the lines before tax, so the figure the cashier reads out is the
// figure the invoice collects.

const medicine = (over: Partial<MedicineItem> = {}) =>
  ({
    id: 1, name_en: 'M', name_ar: 'م', selling_price: 100, strips_per_box: 1, tablets_per_strip: 1,
    available_tablets: 1000, ...over,
  }) as MedicineItem;

const line = (over: Partial<PosLine> = {}): PosLine => ({ medicine: medicine(), boxes: 1, strips: 0, tabs: 0, discount: 0, ...over });

const inputs = (over: Partial<TotalsInput> = {}): TotalsInput => ({
  invoiceDiscount: 0, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap: 100, taxRatePct: 14, ...over,
});

describe('computeTotals prices the tax line by line (#2163)', () => {
  it('charges no tax on a cart of exempt medicines', () => {
    const t = computeTotals([line({ medicine: medicine({ tax_treatment: 'exempt' }) })], inputs());
    expect(t.taxAmount).toBe(0);
    expect(t.totalDue).toBe(100);
  });

  it('charges the rate on the shop line only when the basket is mixed', () => {
    const t = computeTotals(
      [line({ medicine: medicine({ tax_treatment: 'shop' }) }), line({ medicine: medicine({ tax_treatment: 'exempt' }) })],
      inputs(),
    );
    expect(t.taxAmount).toBe(14);
    expect(t.totalDue).toBe(214);
  });

  it('spreads the invoice discount over the lines before tax', () => {
    const t = computeTotals(
      [line({ medicine: medicine({ tax_treatment: 'shop' }) }), line({ medicine: medicine({ tax_treatment: 'exempt' }) })],
      inputs({ invoiceDiscount: 10 }),
    );
    expect(t.taxAmount).toBe(13.3);
    expect(t.totalDue).toBe(203.3);
  });

  it('spreads the discount by value, not evenly, before taxing the shop lines', () => {
    const t = computeTotals(
      [line({ medicine: medicine({ tax_treatment: 'shop' }), boxes: 3 }), line({ medicine: medicine({ tax_treatment: 'exempt' }) })],
      inputs({ invoiceDiscount: 100 }),
    );
    // 100.00 over 300.00 and 100.00 is 75.00 and 25.00, so the shop line is taxed on 225.00: 31.50. Split evenly it
    // would be taxed on 250.00 and the customer would be told 35.00.
    expect(t.taxAmount).toBe(31.5);
    expect(t.totalDue).toBe(331.5);
  });

  it('leaves a basket entirely at the shop rate exactly as it was', () => {
    const t = computeTotals([line(), line({ boxes: 2 })], inputs({ invoiceDiscount: 10 }));
    expect(t.taxAmount).toBe(40.6);
    expect(t.totalDue).toBe(330.6);
  });
});
