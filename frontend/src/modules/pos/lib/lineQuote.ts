import { apiRequest } from '@/shared/api/api';
import { lineSignature, quoteAnswersLine, quotePartsOf, type LineQuoteLike, type QuotedPart } from './posMath';
import { MedicineItem } from '@/shared/types';
import type { PosLine } from './posMath';

// The price of a line is the server's to say. Under pricing_policy=batch_price the shop charges the batch's own
// selling price, and a line can span batches (FEFO), so the price belongs to the quantity, not to the medicine:
// the till asks for each unit on the line and shows the answer.

// which units a line holds, and the signature that identifies them, are the line's own maths (posMath): the same
// functions the till uses to read a quote back, so a quote and the line it answers are never described differently
export type QuotePart = QuotedPart;
export type LineQuote = LineQuoteLike;
export { lineSignature, quotePartsOf };

const round2 = (v: number) => Math.round(v * 100) / 100;

/** Asks the server what it will charge for this line, part by part, and adds the parts up. */
export async function quoteLine(medicine: MedicineItem, branchId: number, l: { boxes: number; strips: number; tabs: number }): Promise<LineQuote> {
  const signature = lineSignature(l);
  const parts = quotePartsOf(l);
  const answers = await Promise.all(
    parts.map((p) =>
      apiRequest<{ unit_price: number; line_total: number; branch_id: number }>(
        `/api/sales/line-price?medicine_id=${medicine.id}&branch_id=${branchId}&quantity=${p.quantity}&unit=${p.unit}`
      )
    )
  );
  answers.forEach((a) => {
    // an answer that is not a price is not a price: better no number on the line than a made-up one
    if (!a || !Number.isFinite(a.unit_price) || !Number.isFinite(a.line_total)) throw new Error('line_price_invalid');
    // and an answer for another branch is not this till's price, however well it adds up (#2640)
    if (Number(a.branch_id) !== Number(branchId)) throw new Error('line_price_other_branch');
  });
  const rows: QuotePart[] = parts.map((p, i) => ({
    unit: p.unit,
    quantity: p.quantity,
    unit_price: answers[i].unit_price,
    line_total: answers[i].line_total,
  }));
  return { signature, total: round2(rows.reduce((sum, r) => round2(sum + r.line_total), 0)), parts: rows, branch_id: branchId };
}

/** The quote that still describes this line, or nothing: an answer to a line that has since changed is not a price,
 * and neither is an answer whose own parts do not add up to what it says (posMath.quoteAnswersLine). */
export const quoteFor = (quotes: Record<string, LineQuote>, l: PosLine & { lid: string }, branchId?: number): LineQuote | undefined => {
  const q = quotes[l.lid];
  return quoteAnswersLine(q, l, branchId) ? q : undefined;
};
