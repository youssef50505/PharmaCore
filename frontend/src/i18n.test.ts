import { describe, expect, it } from 'vitest';
import { formatPct } from './i18n';

describe('formatPct', () => {
  it('keeps the minus on the left and one digit style per language', () => {
    expect(formatPct(-135.2, 'en')).toBe('-135.2%');
    expect(formatPct(12.5, 'en')).toBe('12.5%');
    const ar = formatPct(-135.2, 'ar').replace('\u200F', '');
    expect(ar.startsWith('-')).toBe(true);
    expect(ar).toContain('٪');
    expect(ar).not.toMatch(/[0-9]/); // Arabic-Indic digits like the money format
  });
  it('handles empty values', () => {
    expect(formatPct(null, 'en')).toBe('0%');
  });
});

import { formatEGP } from './i18n';
describe('formatEGP', () => {
  it('puts the sign first and keeps zero unsigned', () => {
    expect(formatEGP(-50, 'en')).toBe('-EGP 50.00');
    expect(formatEGP(-50, 'ar').replace('\u200F', '').startsWith('-')).toBe(true);
    expect(formatEGP(-0.001, 'en')).toBe('EGP 0.00');
    expect(formatEGP(1234.5, 'en')).toBe('EGP 1,234.50');
  });
});
