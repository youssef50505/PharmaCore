import { describe, expect, it } from 'vitest';
import { parseCount, toAsciiDigits } from '@/modules/inventory/lib/countInput';

describe('parseCount', () => {
  it('accepts whole numbers, zero and Arabic digits', () => {
    expect(parseCount('12')).toEqual({ ok: true, value: 12 });
    expect(parseCount('0')).toEqual({ ok: true, value: 0 });
    expect(parseCount(' ٥ ')).toEqual({ ok: true, value: 5 });
    expect(parseCount('١٢٣')).toEqual({ ok: true, value: 123 });
    expect(parseCount('۴۵')).toEqual({ ok: true, value: 45 });
    expect(parseCount('7.0')).toEqual({ ok: true, value: 7 });
  });
  it('refuses empty, negative, decimal, text and huge input instead of turning it into 0', () => {
    expect(parseCount('')).toEqual({ ok: false, reason: 'empty' });
    expect(parseCount('-5')).toEqual({ ok: false, reason: 'negative' });
    expect(parseCount('-٥')).toEqual({ ok: false, reason: 'negative' });
    expect(parseCount('2.5')).toEqual({ ok: false, reason: 'decimal' });
    expect(parseCount('٢٫٥')).toEqual({ ok: false, reason: 'decimal' });
    expect(parseCount('abc')).toEqual({ ok: false, reason: 'invalid' });
    expect(parseCount('1e3')).toEqual({ ok: false, reason: 'invalid' });
    expect(parseCount('999999999999')).toEqual({ ok: false, reason: 'too_big' });
  });
  it('converts digits', () => { expect(toAsciiDigits('٠١٢٣٤٥٦٧٨٩')).toBe('0123456789'); });
});
