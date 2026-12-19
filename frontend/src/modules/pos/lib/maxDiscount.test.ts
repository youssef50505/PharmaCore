import { describe, expect, it } from 'vitest';
import { MedicineItem } from '@/shared/types';
import { computeTotals, maxManualDiscount } from '@/modules/pos/lib/posMath';

// The three lines the QC tester measured, plus a large invoice where the old percentage tolerance let a piastre
// through. The gross is the server's own quote for the line, so the test is about the cap and nothing else.
const med = { id: 5, selling_price: 1, strips_per_box: 1, tablets_per_strip: 1, available_quantity: 999, available_tablets: 999 } as unknown as MedicineItem;
// one box, priced by the server's own quote for that box: the gross the cap is measured against
const cart = (gross: number) => [{
  medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0,
  quote: { signature: 'box:1', total: gross, parts: [{ unit: 'box' as const, quantity: 1, unit_price: gross, line_total: gross }] },
}];
const totals = (gross: number, invoiceDiscount: number, cap = 10) =>
  computeTotals(cart(gross), { invoiceDiscount, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap });

describe('the cashier discount cap, floored to the piastre', () => {
  it('offers the largest discount the server accepts on the lines the tester measured', () => {
    expect(maxManualDiscount(5.76, 10)).toBe(0.57); // 10% is 0.576: the server takes 0.57 and refuses 0.58
    expect(maxManualDiscount(13.44, 10)).toBe(1.34); // 1.344
    expect(maxManualDiscount(19.2, 10)).toBe(1.92); // exactly 10%, already a whole piastre
  });

  it('accepts the maximum it offers and refuses one piastre more', () => {
    for (const [gross, max] of [[5.76, 0.57], [13.44, 1.34], [19.2, 1.92]] as const) {
      expect(totals(gross, max).overCap, `gross ${gross} at the maximum ${max}`).toBe(false);
      expect(totals(gross, max + 0.01).overCap, `gross ${gross} one piastre over`).toBe(true);
    }
  });

  it('never lets through the piastre the percentage tolerance used to allow', () => {
    // a 10,000.00 invoice: 10% is 1,000.00, and 1,000.01 is 10.0001% - inside the old +0.0001 tolerance, above the
    // server's exact cap, so the till said fine and the server answered 403
    expect(totals(10000, 1000).overCap).toBe(false);
    expect(totals(10000, 1000.01).overCap).toBe(true);
  });

  it('leaves the owner capped only by the invoice value', () => {
    expect(maxManualDiscount(100, 100)).toBe(100);
    expect(maxManualDiscount(5.76, 100)).toBe(5.76);
  });
});
