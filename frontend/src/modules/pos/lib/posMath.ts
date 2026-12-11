import { MedicineItem } from '@/shared/types';
import { parseMoney } from '@/shared/lib/countInput';

// Pure money and unit maths of the POS screen. No React, no state: everything here is unit tested.

export type Unit = 'box' | 'strip' | 'tablet';

export interface QuotedPart {
  unit: Unit;
  quantity: number;
  unit_price: number;
  line_total: number;
}

/** The server's answer for one line: which units, in what quantities, at what price, and their sum. */
export interface LineQuoteLike {
  /** the exact line this answer belongs to; a line that changed since is not this answer's line */
  signature: string;
  total: number;
  parts: QuotedPart[];
  /** the branch the server priced this line for: a quote from another counter is not a price here (#2640) */
  branch_id?: number;
}

/** One cart line: how many boxes, strips and tablets of one medicine, and an EGP discount on the whole line. */
export interface PosLine {
  medicine: MedicineItem;
  boxes: number;
  strips: number;
  tabs: number;
  discount: number;
  /** the server's answer for exactly this line; the till shows it instead of its own maths */
  quote?: LineQuoteLike;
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

/** The most a role may take off an invoice, floored to the piastre.
 *
 * The server compares the combined discount against exactly cap% of the invoice before tax and allows no
 * tolerance: on a 5.76 line it takes 0.57 (9.8958%) and refuses 0.58 (10.0694%). The till used to compare
 * percentages with a +0.0001 tolerance instead, so on a large invoice it let a piastre through that the server
 * refuses - a 10,000.00 invoice accepted 1,000.01 (10.0001%). Flooring the cap to the piastre gives the server's
 * own answer on every line, so the figure the till offers is always one the server accepts. */
export const maxManualDiscount = (grossSubtotal: number, capPct: number): number => {
  const grossCents = Math.round(Math.max(0, grossSubtotal) * 100);
  return Math.max(0, Math.floor((grossCents * Math.max(0, capPct)) / 100 + 1e-9)) / 100;
};

/** The server's `allocate_money` (backend/app/shared/values.py), in whole piastres: floor each line's exact share,
 * then hand the piastres left over to the lines rounded down the furthest, a tie going to the later line. The parts
 * always add up to the amount being split, which is what lets the till spread an invoice discount over the lines
 * before tax exactly as the server does (#2163). */
const allocateMoney = (total: number, weights: number[]): number[] => {
  const totalCents = Math.round(total * 100);
  const weightSum = weights.reduce((a, w) => a + w, 0);
  const out = weights.map(() => 0);
  if (totalCents === 0 || weightSum === 0) return out;
  const exact = weights.map((w) => (totalCents * w) / weightSum);
  const shares = exact.map((v) => Math.floor(v + 1e-9));
  const left = totalCents - shares.reduce((a, v) => a + v, 0);
  if (left > 0) {
    const order = exact
      .map((v, i) => ({ rem: v - shares[i], i }))
      .sort((a, b) => b.rem - a.rem || b.i - a.i);
    for (const o of order.slice(0, left)) shares[o.i] += 1;
  }
  return shares.map((s) => s / 100);
};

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

export const quotePartsOf = (l: { boxes: number; strips: number; tabs: number }): { unit: Unit; quantity: number }[] =>
  ([['box', l.boxes], ['strip', l.strips], ['tablet', l.tabs]] as [Unit, number][])
    .filter(([, quantity]) => quantity > 0)
    .map(([unit, quantity]) => ({ unit, quantity }));

/** Identifies the line a quote answers: the same units in the same quantities, nothing else. */
export const lineSignature = (l: { boxes: number; strips: number; tabs: number }): string =>
  quotePartsOf(l).map((p) => `${p.unit}:${p.quantity}`).join('|');

/** Whether this quote is a price for this line, checked four ways: the signature it was asked with, the units and
 * quantities it describes, its parts adding up to the total it carries, and every part multiplying out to its own
 * line total. A quote that fails any of them is not this line's price, whatever the server sent: the till shows no
 * figure rather than a figure it cannot derive from the answer's own parts.
 *
 * The part check allows half a piastre per unit of rounding. The server rounds the unit price to the piastre and
 * keeps the line total exact, so a 12-box line quoted at 61.33 carries a total of 736.00, not 735.96 - and a part
 * that says 68.00 x 1 = 680.00 is nine piastres a unit outside anything rounding can explain. */
export const quoteAnswersLine = (q: LineQuoteLike | undefined, l: { boxes: number; strips: number; tabs: number }, branchId?: number): boolean => {
  if (!q || q.signature !== lineSignature(l)) return false;
  // a price read from another branch's shelf is not this till's price, whatever it adds up to (#2640)
  if (branchId !== undefined && q.branch_id !== branchId) return false;
  const own = quotePartsOf(l);
  if (own.length !== q.parts.length) return false;
  let sum = 0;
  for (let i = 0; i < own.length; i += 1) {
    const part = q.parts[i];
    if (part.unit !== own[i].unit || part.quantity !== own[i].quantity) return false;
    if (Math.abs(round2(part.unit_price * part.quantity) - part.line_total) > Math.max(0.01, 0.005 * part.quantity)) return false;
    sum = round2(sum + part.line_total);
  }
  return Math.abs(sum - q.total) <= 0.005;
};

/** The quote's total when the quote is a price for this line, and nothing when it is not. */
const quotedGrossOf = (l: Parts): number | undefined => {
  const q = (l as Parts & { quote?: LineQuoteLike }).quote;
  return quoteAnswersLine(q, l) && q ? q.total : undefined;
};

export const lineGross = (l: Parts) => {
  // a price the server quoted for this exact line wins over the till's own arithmetic: under batch_price the shop
  // charges the batch's price, and the till must show what will be posted, not what the shelf label says
  const quoted = quotedGrossOf(l);
  if (quoted !== undefined) return quoted;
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
export function computeTotals(cart: PosLine[], i: TotalsInput) {
  const grossSubtotal = cart.reduce((a, l) => a + lineGross(l), 0);
  const lineDiscounts = cart.reduce((a, l) => a + l.discount, 0);
  const netLines = Math.max(0, grossSubtotal - lineDiscounts);
  const loyaltyDiscount = i.redeemPoints * 0.5;
  const manualDiscount = lineDiscounts + i.invoiceDiscount;
  const discountPct = grossSubtotal > 0 ? (manualDiscount / grossSubtotal) * 100 : 0;
  // the cap as an amount, floored to the piastre: what the till offers is what the server takes, never a piastre more
  const maxDiscount = maxManualDiscount(grossSubtotal, i.cap);
  const overCap = Math.round(manualDiscount * 100) > Math.round(maxDiscount * 100);
  const overSubtotal = i.invoiceDiscount + loyaltyDiscount > netLines + 0.0001;
  // Same order as the server: tax on the discounted net, then the wallet fee on the customer's share of the taxed total.
  const taxable = Math.max(0, fixed2(netLines - i.invoiceDiscount - loyaltyDiscount));
  // Per line, in the server's order (#2163, backend cart_tax): each line's own discount, then the invoice discount
  // and the redeemed points spread over the lines by weight in whole piastres, then the rate on the lines whose own
  // treatment is "shop" only. A basket entirely at the shop rate keeps the single-figure arithmetic it always had, so
  // nothing moves for the shops that sell no exempt medicine.
  const treatments = cart.map((l) => l.medicine.tax_treatment ?? 'shop');
  let taxAmount: number;
  if (treatments.every((t) => t === 'shop')) {
    taxAmount = pctOfCents(taxable, i.taxRatePct ?? 0);
  } else {
    const lineNets = cart.map((l) => Math.max(0, fixed2(lineGross(l) - l.discount)));
    const shares = allocateMoney(Math.min(fixed2(i.invoiceDiscount + loyaltyDiscount), netLines), lineNets);
    taxAmount = fixed2(
      cart.reduce((sum, _l, idx) => {
        const lineTaxable = Math.max(0, fixed2(lineNets[idx] - shares[idx]));
        return sum + (treatments[idx] === 'shop' ? pctOfCents(lineTaxable, i.taxRatePct ?? 0) : 0);
      }, 0),
    );
  }
  const totalDue = fixed2(taxable + taxAmount);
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
  return { grossSubtotal, lineDiscounts, netLines, loyaltyDiscount, manualDiscount, discountPct, maxDiscount, overCap, overSubtotal, taxable, taxAmount, totalDue, hasCart, walletFee, amountDue, paidNum, diff, changeDue, underpaid };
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
    return { medicine_id: l.medicine.id, quantity: x.q, discount_amount: Math.min(Math.max(0, d), g), unit: x.u, unit_price: x.p };
  });
}

/** The three quantity columns of one cart line. */
export type PartKey = 'boxes' | 'strips' | 'tabs';
export interface PartCounts { boxes: number; strips: number; tabs: number }

export interface ClampedCounts extends PartCounts {
  /** the per-unit ceiling (strips in a box, tablets in a strip) cut the typed number */
  overLim: boolean;
  /** that ceiling, so the message the cashier sees can name it */
  lim: number;
  /** tablets the typed column may take when the shelf cut it; undefined when nothing was cut */
  room?: number;
  /** strips that were on the line and were removed to make room for the column the cashier typed in */
  freedStrips: number;
  /** tablets that were on the line and were removed the same way */
  freedTabs: number;
}

/** Tablets a line's three columns add up to. */
export const countsTablets = (q: PartCounts, m: MedicineItem) =>
  q.boxes * tabsPerBox(m) + q.strips * Math.max(1, m.tablets_per_strip || 1) + q.tabs;

const unitOfKey = (m: MedicineItem, key: PartKey) =>
  unitSize(m, key === 'boxes' ? 'box' : key === 'strips' ? 'strip' : 'tablet');

/**
 * The stock clamp for one typed quantity (#2683). The column the cashier typed in wins: when the shelf cannot hold the
 * typed number, the smaller units already on the line give way to it before the typed column is cut.
 *
 * Without that, a line the register opened by itself as one strip (a medicine sold by strips is added as 1 strip, not
 * 1 box) refuses the box the cashier asks for: the shelf has one box left, the strip on the line leaves room for zero
 * boxes, and the field lands on 0 - the last box in the branch becomes unsellable and nothing on screen says why.
 */
export const clampPartCounts = (
  q: PartCounts, key: PartKey, raw: number, m: MedicineItem, pool: number,
): ClampedCounts => {
  const unit = unitOfKey(m, key);
  const lim = key === 'strips'
    ? Math.max(1, m.strips_per_box || 1)
    : key === 'tabs' ? Math.max(1, m.tablets_per_strip || 1) : Infinity;
  let v = Math.max(0, Math.floor(raw || 0));
  let overLim = false;
  if (v > lim) {
    v = lim;
    overLim = true;
  }
  const base: PartCounts = { boxes: q.boxes, strips: q.strips, tabs: q.tabs };
  const othersOf = (b: PartCounts) => countsTablets(b, m) - b[key] * unit;
  let out: PartCounts = { ...base, [key]: v };
  let room: number | undefined;
  let freedStrips = 0;
  let freedTabs = 0;
  if (countsTablets(out, m) > pool) {
    room = Math.max(0, pool - othersOf(base));
    let landed = Math.max(0, Math.floor(room / unit));
    // the typed column wins: the smaller units on this line give way to it first
    const smaller: PartKey[] = key === 'boxes' ? ['strips', 'tabs'] : key === 'strips' ? ['tabs'] : [];
    if (landed < v && smaller.length > 0) {
      const freed: PartCounts = { ...base };
      for (const s of smaller) freed[s] = 0;
      const roomFreed = Math.max(0, pool - othersOf(freed));
      const landedFreed = Math.max(0, Math.floor(roomFreed / unit));
      if (landedFreed > landed) {
        landed = landedFreed;
        room = roomFreed;
        out = freed;
        // what the cashier is losing, so the till can say it: a strip taken off the line is a smaller sale than the
        // one they were building (#2683)
        freedStrips = base.strips;
        freedTabs = base.tabs;
      }
    }
    out = { ...out, [key]: landed };
  }
  return { boxes: out.boxes, strips: out.strips, tabs: out.tabs, overLim, lim, room, freedStrips, freedTabs };
};
