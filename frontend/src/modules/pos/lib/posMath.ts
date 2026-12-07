import { MedicineItem } from '@/shared/types';
import { parseMoney } from '@/shared/lib/countInput';

// Pure money and unit maths of the POS screen. No React, no state: everything here is unit tested.

export type Unit = 'box' | 'strip' | 'tablet';

/** One cart line: how many boxes, strips and tablets of one medicine, and an EGP discount on the whole line. */
export interface PosLine {
  medicine: MedicineItem;
  boxes: number;
  strips: number;
  tabs: number;
  discount: number;
  /** this line's supply carries no VAT (an exempt medicine); the invoice rate still applies to the other lines */
  taxExempt?: boolean;
  /** the line gross the server quoted for exactly these quantities; the till shows it instead of its own maths */
  quotedGross?: number;
}

export const WALLET_FEE_PCT = 1; // default 1%, same default as the server (setting wallet_fee_pct)

const round2 = (v: number) => Math.round(v * 100) / 100;
const fixed2 = (v: number) => Number(v.toFixed(2));

/** `pct` of a piaster amount, rounded half up the way the server's Decimal money_round rounds it.
 *
 * The server multiplies exact decimals and rounds the half up, so 10.05 at 10% is 1.01. In floating point
 * 10.05 * 10 / 100 is 1.0049999999999999 and rounds down to 1.00, so the till asked for a total one piaster
 * under the bill: the sale died at F9 on payment_insufficient and the cashier had nothing to explain it with.
 * Multiplying the whole piasters keeps a half piaster exact (net*pct is an integer there), so the two agree. */
const pctOfCents = (amount: number, pct: number) => Math.round(Math.round(amount * 100) * pct / 100) / 100;

export const tabsPerBox = (m: MedicineItem) => Math.max(1, m.strips_per_box || 1) * Math.max(1, m.tablets_per_strip || 1);
export const unitSize = (m: MedicineItem, u: Unit) => (u === 'box' ? tabsPerBox(m) : u === 'strip' ? Math.max(1, m.tablets_per_strip || 1) : 1);
export const unitPrice = (m: MedicineItem, u: Unit) => round2((m.selling_price * unitSize(m, u)) / tabsPerBox(m));
export const maxQty = (m: MedicineItem, u: Unit) => (u === 'box' ? m.available_quantity : Math.floor((m.available_tablets || 0) / unitSize(m, u)));
export const stripsOk = (m: MedicineItem) => (m.strips_per_box || 1) > 1;
export const tabletsOk = (m: MedicineItem) => tabsPerBox(m) > 1;
export const poolTablets = (m: MedicineItem) => (m.available_tablets ?? m.available_quantity * tabsPerBox(m));

export const unitsFor = (m: MedicineItem): Unit[] => {
  const out: Unit[] = ['box'];
  if (stripsOk(m)) out.push('strip');
  if (tabletsOk(m)) out.push('tablet');
  return out;
};

type Parts = { medicine: MedicineItem; boxes: number; strips: number; tabs: number };
export const lineTabs = (l: Parts) => l.boxes * tabsPerBox(l.medicine) + l.strips * unitSize(l.medicine, 'strip') + l.tabs;
export const lineGross = (l: Parts) => {
  // a price the server quoted for this exact line wins over the till's own arithmetic: under batch_price the shop
  // charges the batch's price, and the till must show what will be posted, not what the shelf label says
  const quoted = (l as Parts & { quotedGross?: number }).quotedGross;
  if (typeof quoted === 'number') return quoted;
  return round2(unitPrice(l.medicine, 'box') * l.boxes + unitPrice(l.medicine, 'strip') * l.strips + unitPrice(l.medicine, 'tablet') * l.tabs);
};
export const lineCount = (l: { boxes: number; strips: number; tabs: number }) => l.boxes + l.strips + l.tabs;

export interface TotalsInput {
  invoiceDiscount: number;
  redeemPoints: number;
  paymentMethod: string;
  amountPaid: string; // '' means "paid exactly what is due"
  cap: number; // max combined discount, % of the invoice
  /** estimated insurance company share of the invoice; the customer pays the rest */
  insuranceShare?: number;
  /** shop tax rate % (setting tax_rate); 0 or omitted means no tax */
  taxRatePct?: number;
  /** wallet fee % (setting wallet_fee_pct); omitted uses the server default 1% */
  walletFeePct?: number;
  /** split-tender sums: the wallet legs and the other own legs (cash/card/instapay). When splitWallet is set,
   * the fee is on the bill part the wallet legs settle, never on the whole invoice (server rule). */
  splitWallet?: number;
  splitOther?: number;
}

/** Everything the payment panel shows and the sale button checks, from the cart and the payment inputs. */

/** Split `total` over `weights` in proportion to their size, in whole piasters, so the shares add up to `total`
 *  exactly. The server splits the invoice discount and the tax this way (`allocate_money`), and the till has to do
 *  the same arithmetic or the bill it shows differs from the bill it charges by a piaster (#1683, #1504). */
export function allocateMoney(total: number, weights: number[]): number[] {
  const cents = Math.round(total * 100);
  const wsum = weights.reduce((a, w) => a + w, 0);
  if (!weights.length) return [];
  if (cents === 0 || wsum === 0) return weights.map(() => 0);
  const sign = cents < 0 ? -1 : 1;
  const amount = Math.abs(cents);
  const exact = weights.map((w) => (amount * w) / wsum);
  const shares = exact.map((e) => Math.floor(e));
  let left = amount - shares.reduce((a, b) => a + b, 0);
  if (left > 0) {
    // the lines rounded down the most take the remaining piasters; on an exact tie the later line takes it
    const order = exact
      .map((e, i) => ({ i, rem: e - shares[i] }))
      .sort((a, b) => (b.rem - a.rem) || (b.i - a.i));
    for (const { i } of order.slice(0, left)) shares[i] += 1;
  }
  return shares.map((sh) => (sign * sh) / 100);
}

export function computeTotals(cart: PosLine[], i: TotalsInput) {
  const grossSubtotal = cart.reduce((a, l) => a + lineGross(l), 0);
  const lineDiscounts = cart.reduce((a, l) => a + l.discount, 0);
  const netLines = Math.max(0, grossSubtotal - lineDiscounts);
  const loyaltyDiscount = i.redeemPoints * 0.5;
  const manualDiscount = lineDiscounts + i.invoiceDiscount;
  const discountPct = grossSubtotal > 0 ? (manualDiscount / grossSubtotal) * 100 : 0;
  const overCap = discountPct > i.cap + 0.0001;
  const overSubtotal = i.invoiceDiscount + loyaltyDiscount > netLines + 0.0001;
  // Same order as the server: tax on the discounted net, then the wallet fee on the customer's share of the taxed total.
  // VAT is per line: an exempt line carries none. The invoice discount and the loyalty discount are split over the
  // lines the way the server splits them, and only the taxed lines' share of the net is taxable, so the till's tax and
  // the server's tax are the same number to the piaster (#1683).
  const lineNets = cart.map((l) => Math.max(0, fixed2(lineGross(l) - l.discount)));
  const invoiceAndLoyalty = fixed2(i.invoiceDiscount + loyaltyDiscount);
  const shares = allocateMoney(invoiceAndLoyalty, lineNets);
  const taxable = Math.max(
    0,
    fixed2(
      cart.reduce((sum, l, idx) => (l.taxExempt ? sum : sum + Math.max(0, fixed2(lineNets[idx] - shares[idx]))), 0),
    ),
  );
  const taxAmount = pctOfCents(taxable, i.taxRatePct ?? 0);
  // The customer pays for every line, exempt or not: only the tax is smaller, never the bill (#1683).
  const netTotal = Math.max(0, fixed2(netLines - i.invoiceDiscount - loyaltyDiscount));
  const totalDue = fixed2(netTotal + taxAmount);
  const hasCart = cart.length > 0;
  const customerPart = Math.max(0, fixed2(totalDue - Math.min(i.insuranceShare ?? 0, totalDue)));
  const feeBase = i.splitWallet !== undefined
    ? Math.min(i.splitWallet, Math.max(0, fixed2(customerPart - (i.splitOther ?? 0))))
    : i.paymentMethod === 'wallet' ? customerPart : 0;
  const walletFee = hasCart && feeBase > 0 ? pctOfCents(feeBase, i.walletFeePct ?? WALLET_FEE_PCT) : 0;
  const amountDue = fixed2(customerPart + walletFee);
  const paidNum = i.amountPaid.trim() === '' ? amountDue : (parseMoney(i.amountPaid) ?? amountDue);
  const diff = fixed2(paidNum - amountDue);
  const changeDue = hasCart ? Math.max(0, diff) : 0;
  const underpaid = hasCart && diff < 0;
  return { grossSubtotal, lineDiscounts, netLines, loyaltyDiscount, manualDiscount, discountPct, overCap, overSubtotal, taxable, taxAmount, totalDue, hasCart, walletFee, amountDue, paidNum, diff, changeDue, underpaid };
}

export interface BlockInput {
  hasCart: boolean;
  rxMissing: boolean;
  submitting: boolean;
  overCap: boolean;
  overSubtotal: boolean;
  underpaid: boolean;
  atDoor: boolean;
  /** a credit sale is paid as a whole, so it may be paid in part - but only with a registered customer */
  creditOn: boolean;
  hasCustomer: boolean;
  shiftMissing: boolean;
  customerAddressMissing: boolean;
  deliveryIncomplete: boolean;
  /** a resumed cart whose cover or customer changed and has not been acknowledged yet */
  heldNoticePending?: boolean;
  /** a line changed and the server has not answered with its price yet: the total on screen is not the total */
  priceUpdating?: boolean;
}

/** What stops the Complete Sale button (F9). A credit sale may be paid in part, the rest becomes the customer's debt. */
export function saleBlocked(i: BlockInput): boolean {
  return (
    !i.hasCart || i.rxMissing || i.submitting || i.overCap || i.overSubtotal
    || (i.underpaid && !i.atDoor && !i.creditOn)
    || (i.creditOn && !i.hasCustomer)
    || i.shiftMissing || i.customerAddressMissing || i.deliveryIncomplete
    // every way into a sale reads this, not only the F9 shortcut: the button and Enter in the amount field go
    // straight to handleCompleteSale, and a pending notice has to stop them too
    || !!i.heldNoticePending
    // never ring up a figure the server has not confirmed: a price still in flight is not a price
    || !!i.priceUpdating
  );
}

/** One API row per unit typed on the line. The line discount is split by value; the last row takes the remainder. */
export function splitLineDiscount(l: PosLine, quoted?: { unit: Unit; quantity: number; unit_price: number; line_total: number }[]) {
  // with a server quote the rows are the quote's own parts: same unit, same quantity, the price the server will charge
  const parts = quoted && quoted.length
    ? quoted.map((q) => ({ u: q.unit, q: q.quantity, g: q.line_total, p: q.unit_price }))
    : (['box', 'strip', 'tablet'] as Unit[])
      .map((u) => ({ u, q: u === 'box' ? l.boxes : u === 'strip' ? l.strips : l.tabs }))
      .filter((x) => x.q > 0)
      .map((x) => ({ ...x, g: unitPrice(l.medicine, x.u) * x.q, p: unitPrice(l.medicine, x.u) }));
  const gross = parts.reduce((sum, x) => round2(sum + x.g), 0);
  let left = l.discount;
  return parts.map((x, i) => {
    const g = x.g;
    const d = i === parts.length - 1 ? left : round2((l.discount * g) / (gross || 1));
    left = round2(left - d);
    // unit_price is what the till showed for this unit: the server compares it and refuses a sale whose
    // price moved under the cart (price_changed) instead of billing the customer a price he never saw
    return { medicine_id: l.medicine.id, quantity: x.q, discount_amount: Math.min(Math.max(0, d), g), unit: x.u, unit_price: x.p, tax_exempt: Boolean(l.taxExempt) };
  });
}
