import { describe, expect, it } from 'vitest';
import { expiryHint } from './expiryHint';

describe('expiryHint', () => {
  it('classifies by days from today', () => {
    expect(expiryHint('2026-11-27', 60, '2026-11-28')).toBe('expired');
    expect(expiryHint('2026-11-28', 60, '2026-11-28')).toBe('near');
    expect(expiryHint('2027-01-27', 60, '2026-11-28')).toBe('near');
    expect(expiryHint('2027-01-28', 60, '2026-11-28')).toBe('ok');
    expect(expiryHint(null, 60, '2026-11-28')).toBe('ok');
    expect(expiryHint('bad', 60, '2026-11-28')).toBe('ok');
  });
});
