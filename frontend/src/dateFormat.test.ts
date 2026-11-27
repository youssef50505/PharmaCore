import { describe, expect, it } from 'vitest';
import { formatDate, formatDateTime, formatTime } from './dateFormat';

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
