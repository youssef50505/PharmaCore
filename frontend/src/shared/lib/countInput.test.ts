import { describe, expect, it } from 'vitest';
import { parseCount, parseMoney } from '@/shared/lib/countInput';

describe('parseCount', () => {
  it('reads English, Arabic-Indic and Persian digits', () => {
    expect(parseCount('12')).toEqual({ value: 12 });
    expect(parseCount('١٢')).toEqual({ value: 12 });
    expect(parseCount('۱۲')).toEqual({ value: 12 });
    expect(parseCount(' 1,000 ')).toEqual({ value: 1000 });
  });
  it('treats blank as empty, not zero', () => {
    expect(parseCount('')).toEqual({ empty: true });
    expect(parseCount('   ')).toEqual({ empty: true });
    expect(parseCount('0')).toEqual({ value: 0 });
  });
  it('names what is wrong', () => {
    expect(parseCount('-3')).toEqual({ error: 'negative' });
    expect(parseCount('٢٫٥')).toEqual({ error: 'decimal' });
    expect(parseCount('2.5')).toEqual({ error: 'decimal' });
    expect(parseCount('abc')).toEqual({ error: 'invalid' });
    expect(parseCount('1e3')).toEqual({ error: 'invalid' });
    expect(parseCount('999999999999')).toEqual({ error: 'too_big' });
    expect(parseCount('5.0')).toEqual({ value: 5 });
  });
});

describe('parseMoney', () => {
  it('reads Arabic-Indic and Persian digits, Arabic decimal point and thousands separators', () => {
    expect(parseMoney('١٠٠')).toBe(100);
    expect(parseMoney('۶۴٫۵')).toBe(64.5);
    expect(parseMoney('1,234.5')).toBe(1234.5);
    expect(parseMoney(' 42 ')).toBe(42);
  });
  it('returns null for empty or non-numeric text', () => {
    expect(parseMoney('')).toBeNull();
    expect(parseMoney('abc')).toBeNull();
    expect(parseMoney('1.2.3')).toBeNull();
  });
});
