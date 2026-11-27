import { describe, expect, it } from 'vitest';
import { formatHours } from '@/shared/i18n/formatHours';

describe('formatHours', () => {
  it('formats hours and minutes', () => expect(formatHours(1.25, false)).toBe('1h 15m'));
  it('never shows 60 minutes', () => expect(formatHours(1.999, false)).toBe('2h 00m'));
  it('uses Arabic digits in Arabic', () => expect(formatHours(2.5, true)).toBe('٢س ٣٠د'));
  it('handles bad input', () => { expect(formatHours(NaN, false)).toBe('0h 00m'); expect(formatHours(-1, false)).toBe('0h 00m'); });
});
