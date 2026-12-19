import { describe, expect, it, vi } from 'vitest';

const calls: string[] = [];
vi.mock('@/shared/api/api', () => ({
  apiRequest: vi.fn(async (path: string) => {
    calls.push(path);
    // the server charges the batch price: 30 a box, 10 a strip, 1 a tablet, and names the branch it priced for
    const branch_id = Number(new URL(path, 'http://till.local').searchParams.get('branch_id'));
    if (path.includes('unit=box')) return { unit_price: 30, line_total: 30, branch_id };
    if (path.includes('unit=strip')) return { unit_price: 10, line_total: 20, branch_id };
    return { unit_price: 1, line_total: 3, branch_id };
  }),
}));

import { lineSignature, quoteFor, quoteLine, quotePartsOf } from './lineQuote';

const med = { id: 7, selling_price: 25 } as any;
const line = (over = {}) => ({ medicine: med, boxes: 1, strips: 2, tabs: 3, discount: 0, ...over });

describe('lineQuote', () => {
  it('asks for every unit on the line and adds the server totals up', async () => {
    calls.length = 0;
    const q = await quoteLine(med, 1, line());
    expect(calls).toHaveLength(3);
    expect(calls[0]).toContain('/api/sales/line-price?medicine_id=7&branch_id=1&quantity=1&unit=box');
    expect(q.total).toBe(53);
    expect(q.parts.map((p) => [p.unit, p.quantity, p.unit_price])).toEqual([
      ['box', 1, 30],
      ['strip', 2, 10],
      ['tablet', 3, 1],
    ]);
  });

  it('a line with no units is not a line, and asks the server nothing', async () => {
    calls.length = 0;
    expect(quotePartsOf({ boxes: 0, strips: 0, tabs: 0 })).toEqual([]);
    const q = await quoteLine(med, 1, { boxes: 0, strips: 0, tabs: 0 });
    expect(calls).toHaveLength(0);
    expect(q.total).toBe(0);
  });

  it('the signature changes with the quantities, so a stale answer cannot sit on a changed line', () => {
    expect(lineSignature({ boxes: 1, strips: 0, tabs: 0 })).toBe('box:1');
    expect(lineSignature({ boxes: 2, strips: 0, tabs: 0 })).toBe('box:2');
    expect(lineSignature({ boxes: 1, strips: 0, tabs: 0 })).not.toBe(lineSignature({ boxes: 1, strips: 1, tabs: 0 }));
  });

  it('quoteFor refuses an answer whose own parts do not add up to the total it carries', () => {
    // 68.00 for one box, 680.00 for the line, in the same part: the till must not read a price out of it
    const lying = { signature: 'box:1', total: 680, parts: [{ unit: 'box' as const, quantity: 1, unit_price: 68, line_total: 680 }] };
    expect(quoteFor({ 'l-1': lying }, { lid: 'l-1', medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0 })).toBeUndefined();
  });

  it('an answer for another branch is not this till\'s price, however well it adds up (#2640)', async () => {
    const q = await quoteLine(med, 1, line());
    expect(q.branch_id).toBe(1);
    // the same quote is a price at branch 1 and not a price at branch 2
    expect(quoteFor({ 'l-1': q }, { lid: 'l-1', ...line() }, 1)?.total).toBe(53);
    expect(quoteFor({ 'l-1': q }, { lid: 'l-1', ...line() }, 2)).toBeUndefined();
    // a quote that does not name a branch cannot prove it belongs to the till asking
    const anonymous = { signature: 'box:1', total: 30, parts: [{ unit: 'box' as const, quantity: 1, unit_price: 30, line_total: 30 }] };
    expect(quoteFor({ 'l-1': anonymous }, { lid: 'l-1', medicine: med, boxes: 1, strips: 0, tabs: 0, discount: 0 }, 1)).toBeUndefined();
  });

  it('quoteFor only answers for the exact line it was asked about', async () => {
    const q = await quoteLine(med, 1, line());
    const quotes = { 'l-1': q };
    expect(quoteFor(quotes, { lid: 'l-1', ...line() })?.total).toBe(53);
    expect(quoteFor(quotes, { lid: 'l-1', ...line({ boxes: 2 }) })).toBeUndefined();
    expect(quoteFor(quotes, { lid: 'l-2', ...line() })).toBeUndefined();
  });
});
