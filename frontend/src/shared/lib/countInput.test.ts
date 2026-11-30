import { describe, expect, it } from 'vitest';
import { parseCount } from '@/shared/lib/countInput';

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
