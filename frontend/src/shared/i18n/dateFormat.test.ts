import { describe, expect, it } from 'vitest';
import { formatDate, formatDateTime, formatHM, formatHoursMin, formatMonth, formatTime } from '@/shared/i18n/dateFormat';

describe('dateFormat', () => {
  const d = new Date(2026, 10, 25, 14, 5);
  it('uses Arabic-Indic digits in Arabic and Latin in English', () => {
    expect(formatDate(d, 'ar')).not.toMatch(/[0-9]/);
    expect(formatTime(d, 'ar')).not.toMatch(/[0-9]/);
    expect(formatDate(d, 'en')).toBe('25/11/2026');
    expect(formatTime(d, 'en')).toBe('14:05');
    expect(formatDateTime(d, 'en')).toBe('25/11/2026 14:05');
  });
  it('returns a dash for empty or invalid values', () => {
    expect(formatDate(null, 'ar')).toBe('-');
    expect(formatTime('nope', 'en')).toBe('-');
    expect(formatDateTime('', 'en')).toBe('-');
  });
});

describe('formatMonth', () => {
  it('shows a YYYY-MM month as a named localized month', () => {
    expect(formatMonth('2026-11', 'en')).toBe('November 2026');
    expect(formatMonth('2026-11', 'ar')).toContain('نوفمبر');
    expect(formatMonth('2026-11', 'ar')).not.toMatch(/[0-9]/);
  });
  it('passes through anything that is not a YYYY-MM month', () => {
    expect(formatMonth('junk', 'en')).toBe('junk');
    expect(formatMonth(null, 'ar')).toBe('-');
  });
});

describe('formatHoursMin', () => {
  it('rounds to whole minutes first: 1.9999 hours is 2h 00m, never 1h 60m', () => {
    expect(formatHoursMin(1.9999, 'en')).toBe('2h 00m');
    expect(formatHoursMin(7.0833, 'en')).toBe('7h 05m');
  });
  it('uses Arabic-Indic digits and Arabic unit letters in Arabic', () => {
    expect(formatHoursMin(1.5, 'ar')).toBe('١س ٣٠د');
  });
  it('treats missing, zero and negative values as zero', () => {
    expect(formatHoursMin(undefined, 'en')).toBe('0h 00m');
    expect(formatHoursMin(0, 'en')).toBe('0h 00m');
    expect(formatHoursMin(-2, 'en')).toBe('0h 00m');
  });
});

describe('formatHoursMin edge cases', () => {
  it('never shows 60 minutes', () => expect(formatHoursMin(1.999, 'en')).toBe('2h 00m'));
  it('uses Arabic digits in Arabic', () => expect(formatHoursMin(2.5, 'ar')).toBe('٢س ٣٠د'));
  it('handles bad input', () => { expect(formatHoursMin(NaN, 'en')).toBe('0h 00m'); expect(formatHoursMin(-1, 'en')).toBe('0h 00m'); });
});

describe('formatHM', () => {
  it('keeps 24h Latin digits in English', () => expect(formatHM('09:00', 'en')).toBe('09:00'));
  it('uses Arabic-Indic digits in Arabic', () => expect(formatHM('09:00', 'ar').replace(/[\u061C\u200E\u200F\u2066-\u2069]/g, '')).toBe('٠٩:٠٠ ص'));
  it('passes unparseable input through', () => { expect(formatHM('', 'ar')).toBe('-'); expect(formatHM('x', 'en')).toBe('x'); });
});
