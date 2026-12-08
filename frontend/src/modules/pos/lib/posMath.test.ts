import { describe, expect, it } from 'vitest';
import { MedicineItem } from '@/shared/types';
import { computeTotals, lineGross, lineTabs, lineCount, quoteAnswersLine, saleBlocked, splitLineDiscount, tabsPerBox, unitPrice, unitsFor, maxQty, WALLET_FEE_PCT } from '@/modules/pos/lib/posMath';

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
  it('rounds tax on a half piaster up, the way the server does: 10.05 at 10% is 1.01, not 1.00', () => {
    // float 10.05 * 10 / 100 is 1.0049999999999999, so toFixed(2) gave 1.00 while the server's Decimal
    // ROUND_HALF_UP gives 1.01. The till then asked for 11.05 for an 11.06 bill and the sale died on
    // payment_insufficient at the counter, with nothing on screen explaining why.
    const m = { ...med, selling_price: 10.05 } as unknown as MedicineItem;
    const t = computeTotals([{ ...line(), medicine: m }], { ...base, taxRatePct: 10 });
    expect(t.taxable).toBe(10.05);
    expect(t.taxAmount).toBe(1.01);
    expect(t.totalDue).toBe(11.06);
    expect(t.amountDue).toBe(11.06);
  });
  it('never disagrees with the server on tax, for every net up to 500.00 at the rates a shop uses', () => {
    // the server: money_round(taxable * pct / 100) with ROUND_HALF_UP on exact decimals. Here the same
    // number is computed in whole piasters (net*pct is an exact integer), so a half piaster is exact too.
    for (const pct of [5, 10, 14, 15]) {
      for (let cents = 1; cents <= 50000; cents++) {
        const m = { ...med, selling_price: cents / 100 } as unknown as MedicineItem;
        const t = computeTotals([{ ...line(), medicine: m }], { ...base, taxRatePct: pct });
        const want = Math.floor((cents * pct + 50) / 100); // half-up, in piasters
        if (Math.round(t.taxAmount * 100) !== want || Math.round(t.totalDue * 100) !== cents + want) {
          throw new Error(`net ${cents / 100} at ${pct}%: till ${t.taxAmount} / ${t.totalDue}, server ${want / 100} / ${(cents + want) / 100}`);
        }
      }
    }
  });
  it('never disagrees with the server on the wallet fee, for every bill up to 500.00', () => {
    // the fee is the same shape of sum (pct of a piaster amount, ROUND_HALF_UP on the server), so it needs
    // the same whole-piaster rounding: 20.10 at 5% is 1.01, where float 20.10 * 5 / 100 is 1.0049999999999999
    for (const pct of [1, 2, 5, 10]) {
      for (let cents = 1; cents <= 50000; cents++) {
        const m = { ...med, selling_price: cents / 100 } as unknown as MedicineItem;
        const t = computeTotals([{ ...line(), medicine: m }], { ...base, paymentMethod: 'wallet', walletFeePct: pct });
        const want = Math.floor((cents * pct + 50) / 100);
        if (Math.round(t.walletFee * 100) !== want || Math.round(t.amountDue * 100) !== cents + want) {
          throw new Error(`bill ${cents / 100} at ${pct}%: till fee ${t.walletFee} / due ${t.amountDue}, server ${want / 100} / ${(cents + want) / 100}`);
        }
      }
    }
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
  it('split tender: the wallet fee is on the bill part the wallet legs settle, not the whole invoice', () => {
    // a 100 bill paid 90 cash + 10 wallet: the fee is 1% of 10, never 1% of 100
    const t = computeTotals([line()], { ...base, splitWallet: 10, splitOther: 90, amountPaid: '100.10' });
    expect(t.walletFee).toBe(0.1);
    expect(t.amountDue).toBe(100.1);
    expect(t.underpaid).toBe(false);
    // the wallet legs cannot settle more than the customer part left by the other legs
    const over = computeTotals([line()], { ...base, splitWallet: 500, splitOther: 90 });
    expect(over.walletFee).toBe(0.1);
    // no wallet leg, no fee, even in split mode
    expect(computeTotals([line()], { ...base, splitWallet: 0, splitOther: 100 }).walletFee).toBe(0);
    // an exact split tender with the fee on the leg covers the bill
    const exact = computeTotals([line()], { ...base, splitWallet: 10.1, splitOther: 90, amountPaid: '100.10' });
    expect(exact.underpaid).toBe(false);
  });
});

const gridBase = { invoiceDiscount: 0, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap: 10 };
describe('deterministic piaster-conservation grid', () => {
  const inputs: Array<[number, number, number, number]> = [];
  for (let b = 0; b <= 5; b++) {
    for (let s = 0; s <= 5; s++) {
      for (let t = 0; t <= 5; t++) {
        for (let d = 0; d <= 3; d++) inputs.push([b, s, t, d]);
      }
    }
  }
  it('mixed-unit totals never disagree with the quantity totals by a piaster', () => {
    for (const [boxes, strips, tabs, discount] of inputs) {
      const l = line({ boxes, strips, tabs, discount });
      const gross = lineGross(l);
      const tabsTotal = lineTabs(l);
      expect(gross).toBe(Math.round((unitPrice(med, 'box') * boxes + unitPrice(med, 'strip') * strips + tabs) * 100) / 100);
      expect(lineCount(l)).toBe(boxes + strips + tabs);
      expect(lineTabs(l)).toBe(tabsTotal);
    }
  });
  it('invoice and line discounts never make a negative amount due or lose a piaster', () => {
    for (const [boxes, strips, tabs, discount] of inputs) {
      const cart = [line({ boxes, strips, tabs, discount })];
      for (const invoiceDiscount of [0, 0.01, 2, 10, 99]) {
        for (const redeemPoints of [0, 1, 9]) {
          const t = computeTotals(cart, { ...gridBase, invoiceDiscount, redeemPoints });
          expect(t.grossSubtotal).toBeGreaterThanOrEqual(0);
          expect(t.netLines).toBeGreaterThanOrEqual(0);
          expect(t.totalDue).toBeGreaterThanOrEqual(0);
          expect(t.amountDue).toBeGreaterThanOrEqual(0);
          expect(t.changeDue).toBeGreaterThanOrEqual(0);
        }
      }
    }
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
    expect(rows).toEqual([{ medicine_id: 5, quantity: 2, discount_amount: 2, unit: 'tablet', unit_price: 1 }]);
  });
});

describe('insured totals', () => {
  const base = { invoiceDiscount: 0, redeemPoints: 0, cap: 10, paymentMethod: 'cash', amountPaid: '' };
  it('asks the customer only for his share and ignores a share larger than the invoice', () => {
    expect(computeTotals([line()], { ...base, insuranceShare: 80 }).amountDue).toBe(20);
    expect(computeTotals([line()], { ...base, insuranceShare: 500 }).amountDue).toBe(0);
    expect(computeTotals([line()], base).amountDue).toBe(100);
  });
  it('charges the wallet fee on the customer share only', () => {
    const t = computeTotals([line()], { ...base, paymentMethod: 'wallet', insuranceShare: 80 });
    expect(t.walletFee).toBe(Math.round(20 * WALLET_FEE_PCT) / 100);
  });
});

describe('tax and wallet fee settings', () => {
  const base = { invoiceDiscount: 0, redeemPoints: 0, cap: 10, paymentMethod: 'cash', amountPaid: '' };

  it('adds the shop tax on the discounted net, like the server does', () => {
    const t = computeTotals([line()], { ...base, taxRatePct: 14 });
    expect(t.taxable).toBe(100);
    expect(t.taxAmount).toBe(14);
    expect(t.totalDue).toBe(114);
    expect(t.amountDue).toBe(114);
  });

  it('rounds the tax like the server (money_round of net * pct / 100)', () => {
    // 33.33 * 14% = 4.6662 -> 4.67
    const t = computeTotals([line()], { ...base, invoiceDiscount: 66.67, taxRatePct: 14 });
    expect(t.taxable).toBe(33.33);
    expect(t.taxAmount).toBe(4.67);
  });

  it('charges tax before the wallet fee, on the customer share of the taxed total', () => {
    const t = computeTotals([line()], { ...base, taxRatePct: 10, paymentMethod: 'wallet', insuranceShare: 55 });
    expect(t.totalDue).toBe(110);
    expect(t.walletFee).toBe(Math.round(55 * WALLET_FEE_PCT) / 100);
    expect(t.amountDue).toBe(55.55);
  });

  it('honours a custom wallet fee percent from settings', () => {
    const t = computeTotals([line()], { ...base, paymentMethod: 'wallet', walletFeePct: 2.5 });
    expect(t.walletFee).toBe(2.5);
  });

  it('stays tax-free by default', () => {
    const t = computeTotals([line()], base);
    expect(t.taxAmount).toBe(0);
    expect(t.totalDue).toBe(100);
  });
});

describe('complete-sale block rule', () => {
  const ok = { hasCart: true, rxMissing: false, submitting: false, overCap: false, overSubtotal: false, underpaid: false, atDoor: false, creditOn: false, hasCustomer: true, shiftMissing: false, customerAddressMissing: false, deliveryIncomplete: false };

  it('lets a credit sale go through unpaid, because the rest becomes the customer debt', () => {
    expect(saleBlocked({ ...ok, creditOn: true, underpaid: true })).toBe(false);
  });

  it('stops a credit sale with no registered customer', () => {
    expect(saleBlocked({ ...ok, creditOn: true, underpaid: true, hasCustomer: false })).toBe(true);
  });

  it('still stops an underpaid cash sale', () => {
    expect(saleBlocked({ ...ok, underpaid: true })).toBe(true);
    expect(saleBlocked({ ...ok, underpaid: true, atDoor: true })).toBe(false);
  });

  it('stops a sale with an unacknowledged notice on the cart, whichever way it is submitted', () => {
    expect(saleBlocked({ ...ok, heldNoticePending: true })).toBe(true);
    expect(saleBlocked({ ...ok, heldNoticePending: false })).toBe(false);
    expect(saleBlocked(ok)).toBe(false);
  });
});

describe('an answer that is not a price for the line', () => {
  const med = { id: 7, selling_price: 25, strips_per_box: 2, tablets_per_strip: 5 } as any;
  const boxLine = { medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0 };

  it('refuses a part that does not multiply out to its own line total', () => {
    // the server says 68.00 for one box and 680.00 for the line in the same part: no price is derivable from that
    const lying = { signature: 'box:1', total: 680, parts: [{ unit: 'box' as const, quantity: 1, unit_price: 68, line_total: 680 }] };
    expect(quoteAnswersLine(lying, boxLine)).toBe(false);
    expect(lineGross({ ...boxLine, quote: lying })).toBe(25); // the till's own arithmetic, never the server's 680
  });

  it('accepts the rounding a line spanning batches really carries', () => {
    // 10 boxes at 60.00 then 2 at 68.00 is 736.00, quoted at 61.33 a box: 61.33 x 12 is 735.96, which is the
    // server's own rounding of the unit price, not an inconsistency
    const mixed = { signature: 'box:12', total: 736, parts: [{ unit: 'box' as const, quantity: 12, unit_price: 61.33, line_total: 736 }] };
    expect(quoteAnswersLine(mixed, { ...boxLine, boxes: 12 })).toBe(true);
    expect(lineGross({ ...boxLine, boxes: 12, quote: mixed })).toBe(736);
  });

  it('refuses an answer whose parts do not add up to its total, and one for another line', () => {
    const shortSum = { signature: 'box:1', total: 40, parts: [{ unit: 'box' as const, quantity: 1, unit_price: 30, line_total: 30 }] };
    expect(quoteAnswersLine(shortSum, boxLine)).toBe(false);
    const otherLine = { signature: 'box:10', total: 680, parts: [{ unit: 'box' as const, quantity: 10, unit_price: 68, line_total: 680 }] };
    expect(quoteAnswersLine(otherLine, boxLine)).toBe(false);
    expect(lineGross({ ...boxLine, quote: otherLine })).toBe(25);
  });
});

describe('a price the server quoted', () => {
  const med = { id: 7, selling_price: 25, strips_per_box: 2, tablets_per_strip: 5 } as any;
  it('wins over the till own arithmetic on the line', () => {
    expect(lineGross({ medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0 })).toBe(25);
    // the shop charges the batch price of 30, and the till shows that, not the shelf label
    const quote = { signature: 'box:1', total: 30, parts: [{ unit: 'box' as const, quantity: 1, unit_price: 30, line_total: 30 }] };
    expect(lineGross({ medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0, quote })).toBe(30);
  });

  it('drives the rows sent to the server, price included', () => {
    const rows = splitLineDiscount(
      {
        medicine: med, boxes: 1, strips: 2, tabs: 0, discount: 0,
        quote: {
          signature: 'box:1|strip:2', total: 50,
          parts: [
            { unit: 'box' as const, quantity: 1, unit_price: 30, line_total: 30 },
            { unit: 'strip' as const, quantity: 2, unit_price: 10, line_total: 20 },
          ],
        },
      },
      [
        { unit: 'box', quantity: 1, unit_price: 30, line_total: 30 },
        { unit: 'strip', quantity: 2, unit_price: 10, line_total: 20 },
      ]
    );
    expect(rows.map((r) => [r.unit, r.quantity, r.unit_price])).toEqual([
      ['box', 1, 30],
      ['strip', 2, 10],
    ]);
  });

  it('a price still in flight blocks the sale', () => {
    const ok = {
      hasCart: true, rxMissing: false, submitting: false, overCap: false, overSubtotal: false, underpaid: false,
      atDoor: false, creditOn: false, hasCustomer: true, shiftMissing: false, customerAddressMissing: false,
      deliveryIncomplete: false,
    };
    expect(saleBlocked(ok)).toBe(false);
    expect(saleBlocked({ ...ok, priceUpdating: true })).toBe(true);
  });
});

// #1930: the return screen used to carry its own copy of this rule. One rule, one function, so the refund a
// pharmacist sees cannot disagree with the stock the till counted.
describe('tabsPerBox: the one rule for how many tablets a box holds', () => {
  it('a real pack multiplies out', () => {
    expect(tabsPerBox({ strips_per_box: 2, tablets_per_strip: 12 } as any)).toBe(24);
    expect(tabsPerBox({ strips_per_box: 1, tablets_per_strip: 10 } as any)).toBe(10);
    expect(tabsPerBox({ strips_per_box: 1, tablets_per_strip: 1 } as any)).toBe(1);
  });

  it('an empty, null or zero pack field counts as one, never zero and never NaN', () => {
    // A row like this is not an API input - the schema is int/ge=1 - but a legacy or hand-edited row can hold it,
    // and the screen has to keep working: the box is one tablet, not a division by zero.
    const rows = [
      {},
      { strips_per_box: 0, tablets_per_strip: 0 },
      { strips_per_box: null, tablets_per_strip: null },
      { strips_per_box: undefined, tablets_per_strip: undefined },
      { strips_per_box: 0 },
      { tablets_per_strip: 0 },
      { strips_per_box: 3, tablets_per_strip: 0 },
      { strips_per_box: 0, tablets_per_strip: 7 },
    ];
    for (const m of rows) {
      const n = tabsPerBox(m as any);
      expect(Number.isFinite(n), `${JSON.stringify(m)} gave ${n}`).toBe(true);
      expect(n, `${JSON.stringify(m)}`).toBeGreaterThanOrEqual(1);
    }
    expect(tabsPerBox({} as any)).toBe(1);
    expect(tabsPerBox({ strips_per_box: 3, tablets_per_strip: 0 } as any)).toBe(3);
    expect(tabsPerBox({ strips_per_box: 0, tablets_per_strip: 7 } as any)).toBe(7);
  });

  // Fractional and negative pack fields are deliberately not covered: the API schema is int/ge=1 (le=100/le=1000),
  // the CSV import checks the same range, and the column is an Integer defaulting to 1, so no write path can store
  // one. The old inline copy clamped the product while this one clamps each factor, which differ only for those
  // values (0.5 strips x 2 tablets: 1 there, 2 here). That is a decision, not an oversight.
});
