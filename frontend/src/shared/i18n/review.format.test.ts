import { describe, expect, it, beforeEach } from 'vitest';
import { formatPct } from '@/shared/i18n/i18n';
import { na } from '@/shared/i18n/na';
import { formatDate } from '@/shared/i18n/dateFormat';

describe('formatPct', () => {
  it('never shows a negative zero', () => {
    expect(formatPct(-0.04, 'en')).toBe('0%');
    expect(formatPct(-0.04, 'en', true)).toBe('0%');
  });
  it('keeps real signs', () => {
    expect(formatPct(-2.5, 'en')).toBe('-2.5%');
    expect(formatPct(3, 'en', true)).toBe('+3%');
  });
});

describe('na', () => {
  beforeEach(() => localStorage.setItem('pharmacore_lang', 'en'));
  it('uses N/A in English', () => expect(na('  ')).toBe('N/A'));
  it('uses Arabic placeholder in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    expect(na(null)).toBe('غير متاح');
    expect(na(' x ')).toBe('x');
  });
});

describe('formatDate', () => {
  it('treats a bare ISO day as that local day', () => {
    expect(formatDate('2026-03-01', 'en')).toBe('01/03/2026');
  });
});
