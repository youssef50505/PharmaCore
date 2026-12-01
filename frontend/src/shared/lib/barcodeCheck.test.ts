import { describe, expect, it } from 'vitest';
import { hasValidGs1CheckDigit } from './barcodeCheck';

describe('hasValidGs1CheckDigit', () => {
  it('accepts valid GTIN lengths with a correct check digit', () => {
    expect(hasValidGs1CheckDigit('6221234567891')).toBe(true); // EAN-13
    expect(hasValidGs1CheckDigit('06221234567891')).toBe(true); // GTIN-14 (leading zero + same digits)
    expect(hasValidGs1CheckDigit('036000291452')).toBe(true); // UPC-A
    expect(hasValidGs1CheckDigit('96385074')).toBe(true); // EAN-8
  });
  it('rejects a bad check digit', () => {
    expect(hasValidGs1CheckDigit('6221234567890')).toBe(false);
    expect(hasValidGs1CheckDigit('06221001999001')).toBe(false);
  });
  it('ignores codes outside GTIN lengths (internal CODE-128)', () => {
    expect(hasValidGs1CheckDigit('ABC-123')).toBe(null);
    expect(hasValidGs1CheckDigit('12345')).toBe(null);
    expect(hasValidGs1CheckDigit('123456789')).toBe(null); // 9 digits: not a GTIN length
    expect(hasValidGs1CheckDigit('')).toBe(null);
  });
});
