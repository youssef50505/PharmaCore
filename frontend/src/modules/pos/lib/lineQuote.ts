import { apiRequest } from '@/shared/api/api';
import { Unit } from './posMath';
import { MedicineItem } from '@/shared/types';
import type { PosLine } from './posMath';

// The price of a line is the server's to say. Under pricing_policy=batch_price the shop charges the batch's own
// selling price, and a line can span batches (FEFO), so the price belongs to the quantity, not to the medicine:
// the till asks for each unit on the line and shows the answer.

export interface QuotePart {
  unit: Unit;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface LineQuote {
  /** the exact line this answer belongs to; a line that changed since is not this answer's line */
  signature: string;
  total: number;
  parts: QuotePart[];
}

export const quotePartsOf = (l: { boxes: number; strips: number; tabs: number }): { unit: Unit; quantity: number }[] =>
  ([['box', l.boxes], ['strip', l.strips], ['tablet', l.tabs]] as [Unit, number][])
    .filter(([, quantity]) => quantity > 0)
    .map(([unit, quantity]) => ({ unit, quantity }));

/** Identifies the line a quote answers: the same units in the same quantities, nothing else. */
export const lineSignature = (l: { boxes: number; strips: number; tabs: number }): string =>
  quotePartsOf(l).map((p) => `${p.unit}:${p.quantity}`).join('|');

const round2 = (v: number) => Math.round(v * 100) / 100;

/** Asks the server what it will charge for this line, part by part, and adds the parts up. */
export async function quoteLine(medicine: MedicineItem, branchId: number, l: { boxes: number; strips: number; tabs: number }): Promise<LineQuote> {
  const signature = lineSignature(l);
  const parts = quotePartsOf(l);
  const answers = await Promise.all(
    parts.map((p) =>
      apiRequest<{ unit_price: number; line_total: number }>(
        `/api/sales/line-price?medicine_id=${medicine.id}&branch_id=${branchId}&quantity=${p.quantity}&unit=${p.unit}`
      )
    )
  );
  answers.forEach((a) => {
    // an answer that is not a price is not a price: better no number on the line than a made-up one
    if (!a || !Number.isFinite(a.unit_price) || !Number.isFinite(a.line_total)) throw new Error('line_price_invalid');
  });
  const rows: QuotePart[] = parts.map((p, i) => ({
    unit: p.unit,
    quantity: p.quantity,
    unit_price: answers[i].unit_price,
    line_total: answers[i].line_total,
  }));
  return { signature, total: round2(rows.reduce((sum, r) => round2(sum + r.line_total), 0)), parts: rows };
}

/** The quote that still describes this line, or nothing: an answer to a line that has since changed is not a price. */
export const quoteFor = (quotes: Record<string, LineQuote>, l: PosLine & { lid: string }): LineQuote | undefined => {
  const q = quotes[l.lid];
  return q && q.signature === lineSignature(l) ? q : undefined;
};
