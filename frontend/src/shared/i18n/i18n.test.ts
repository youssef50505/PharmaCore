import { describe, expect, it } from 'vitest';
import { formatDate, formatDayMonth, formatPct } from '@/shared/i18n/i18n';

describe('formatPct', () => {
  it('keeps the minus on the left and one digit style per language', () => {
    expect(formatPct(-135.2, 'en')).toBe('-135.2%');
    expect(formatPct(12.5, 'en')).toBe('12.5%');
    const ar = formatPct(-135.2, 'ar').replace(/[\u2066\u2069]/g, '');
    expect(ar.startsWith('-')).toBe(true);
    expect(ar).toContain('٪');
    expect(ar).not.toMatch(/[0-9]/); // Arabic-Indic digits like the money format
  });
  it('handles empty values', () => {
    expect(formatPct(null, 'en')).toBe('0%');
  });
});

import { formatEGP } from '@/shared/i18n/i18n';
describe('formatEGP', () => {
  it('puts the sign first and keeps zero unsigned', () => {
    expect(formatEGP(-50, 'en')).toBe('-EGP 50.00');
    expect(formatEGP(-50, 'ar')).toBe('\u2066-٥٠٫٠٠\u200E\u00A0ج.\u2060م\u2069');
    expect(formatEGP(-0.001, 'en')).toBe('EGP 0.00');
    expect(formatEGP(1234.5, 'en')).toBe('EGP 1,234.50');
  });
  it('never lets the amount and the currency split across lines', () => {
    const ar = formatEGP(1234.5, 'ar');
    expect(ar).not.toMatch(/ /); // no breakable space anywhere in the Arabic token
    expect(ar).toContain('\u00A0');
    expect(ar).not.toMatch(/ج\.\s+م/); // the currency itself cannot split
  });
});

describe('formatDate', () => {
    it('renders Arabic-Indic digits in the Arabic UI', () => {
        const out = formatDate('2026-11-27', 'ar');
        expect(out).toMatch(/٢٠٢٦/);
        expect(out).not.toMatch(/2026/);
    });
    it('renders Western digits in the English UI', () => {
        const out = formatDate('2026-11-27', 'en');
        expect(out).toMatch(/2026/);
        expect(out).not.toMatch(/٢/);
    });
    it('handles datetimes and empty input', () => {
        expect(formatDate(null, 'ar')).toBe('-');
        expect(formatDate(undefined, 'en')).toBe('-');
        expect(formatDate('2026-11-27T18:04:00', 'ar', true)).toMatch(/٢٠٢٦/);
        expect(formatDate('garbage', 'ar')).toBe('-');
    });
});

describe('formatPct withSign', () => {
    it('keeps the explicit plus for positive values', () => {
        expect(formatPct(7.6, 'en', true)).toBe('+7.6%');
        expect(formatPct(-7.6, 'en', true)).toBe('-7.6%');
        expect(formatPct(7.6, 'ar', true)).toContain('+');
    });
    it('defaults to no plus', () => {
        expect(formatPct(7.6, 'en')).toBe('7.6%');
    });
});

describe('formatDayMonth', () => {
    it('uses Arabic-Indic digits in the Arabic UI and omits the year', () => {
        const out = formatDayMonth('2026-11-27', 'ar');
        expect(out).toContain('٢٧');
        expect(out).not.toMatch(/2026|٢٠٢٦/);
    });
    it('uses Western digits in the English UI', () => {
        expect(formatDayMonth('2026-11-27', 'en')).toContain('27');
    });
});

import { localizeDigits } from './i18n';
describe('localizeDigits', () => {
  it('converts digits and separators in Arabic', () => {
    expect(localizeDigits('قيمتها 1,392.00 ج.م.', 'ar')).toBe('قيمتها ١٬٣٩٢٫٠٠ ج.م.');
    expect(localizeDigits('3 مورد', 'ar')).toBe('٣ مورد');
  });
  it('keeps trailing sentence dots and English text', () => {
    expect(localizeDigits('انتهت 5.', 'ar')).toBe('انتهت ٥.');
    expect(localizeDigits('1,392.00 EGP', 'en')).toBe('1,392.00 EGP');
    expect(localizeDigits(null, 'ar')).toBe('');
  });
});
