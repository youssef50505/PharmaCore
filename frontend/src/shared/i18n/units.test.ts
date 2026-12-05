import { describe, expect, it } from 'vitest';
import { unitQty } from '@/shared/i18n/units';

const en = (n: number) => String(n);
const ar = (n: number) => n.toLocaleString('ar-EG', { useGrouping: false });

describe('a count says what it counts', () => {
  it('names boxes in English, singular and plural', () => {
    expect(unitQty(1, 'box', 'en', en)).toBe('1 box');
    expect(unitQty(5, 'box', 'en', en)).toBe('5 boxes');
    expect(unitQty(5, undefined, 'en', en)).toBe('5 boxes');
  });

  it('names strips and tablets too', () => {
    expect(unitQty(2, 'strip', 'en', en)).toBe('2 strips');
    expect(unitQty(3, 'tablet', 'en', en)).toBe('3 tablets');
  });

  it('uses the Arabic counted noun: one, two, three to ten, eleven and more', () => {
    expect(unitQty(1, 'box', 'ar', ar)).toBe('علبة');
    expect(unitQty(2, 'box', 'ar', ar)).toBe('علبتين');
    expect(unitQty(3, 'box', 'ar', ar)).toBe('٣ علب');
    expect(unitQty(12, 'box', 'ar', ar)).toBe('١٢ علبة');
  });

  it('never prints a bare count', () => {
    expect(unitQty(5, 'box', 'en', en)).not.toBe('5');
    expect(unitQty(5, 'box', 'ar', ar)).not.toBe('٥');
  });
});
