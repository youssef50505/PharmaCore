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

describe('sameBarcode', () => {
  it('treats zero-padded GTIN forms as one code and keeps different codes apart', async () => {
    const { sameBarcode } = await import('./barcodeCheck');
    expect(sameBarcode('6221001000014', '06221001000014')).toBe(true);
    expect(sameBarcode('6221001000014', '16221001000014')).toBe(false);
    expect(sameBarcode('ABC-1', 'ABC-1')).toBe(true);
    expect(sameBarcode('0123', '123')).toBe(false); // not a GTIN length: exact strings only
  });
});

import { unwrapInternalQr } from './barcodeCheck';
describe('unwrapInternalQr', () => {
  it('returns the barcode from the Barcode Studio QR payload', () => {
    const payload = JSON.stringify({ id: 4, barcode: '6221009990017', name: 'Panadol', price_egp: '35.00', batch: 'B1', exp: '2027-01-31' });
    expect(unwrapInternalQr(payload)).toBe('6221009990017');
  });
  it('leaves plain barcodes, names and broken JSON alone', () => {
    expect(unwrapInternalQr('6221009990017')).toBe('6221009990017');
    expect(unwrapInternalQr('باراسيتامول')).toBe('باراسيتامول');
    expect(unwrapInternalQr('{not json}')).toBe('{not json}');
    expect(unwrapInternalQr('{"id":1}')).toBe('{"id":1}');
  });
});
