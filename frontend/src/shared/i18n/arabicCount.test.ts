import { describe, expect, it } from 'vitest';
import { AR_DAYS, arCountPhrase, arCounted } from '@/shared/i18n/arabicCount';

const fmt = (n: number) => String(n);

describe('arabicCount', () => {
  it('gives each Arabic count group its own form', () => {
    expect(arCounted(1, AR_DAYS)).toBe('يوم');
    expect(arCounted(2, AR_DAYS)).toBe('يومين');
    expect(arCounted(3, AR_DAYS)).toBe('أيام');
    expect(arCounted(10, AR_DAYS)).toBe('أيام');
    expect(arCounted(11, AR_DAYS)).toBe('يوم');
    expect(arCounted(30, AR_DAYS)).toBe('يوم');
    expect(arCounted(0, AR_DAYS)).toBe('يوم');
  });

  it('drops the numeral where the word already carries the count', () => {
    expect(arCountPhrase(1, AR_DAYS, fmt)).toBe('يوم');
    expect(arCountPhrase(2, AR_DAYS, fmt)).toBe('يومين');
    expect(arCountPhrase(3, AR_DAYS, fmt)).toBe('3 أيام');
    expect(arCountPhrase(12, AR_DAYS, fmt)).toBe('12 يوم');
  });
});
