import { describe, expect, it } from 'vitest';
import { localIsoDate } from '@/shared/i18n/localDate';
import { parseGs1Barcode } from '@/shared/lib/gs1Parser';

describe('parseGs1Barcode', () => {
  it('parses raw FNC1 GS1 DataMatrix with ]d2 AIM prefix', () => {
    const raw = ']d201062210010000141729123110LOT-2029\x1d21SN998877';
    const res = parseGs1Barcode(raw);
    expect(res).toEqual({
      isGs1: true,
      gtin: '06221001000014',
      ean13: '6221001000014',
      expiryDate: '2029-12-31',
      batchNumber: 'LOT-2029',
      serialNumber: 'SN998877',
      isExpired: false,
    });
  });

  it('parses human-readable parenthesized GS1 strings with ]C1 prefix', () => {
    const raw = ']C1(01)06221001000021(17)280615(10)B42A(21)SER-001';
    const res = parseGs1Barcode(raw);
    expect(res.isGs1).toBe(true);
    expect(res.gtin).toBe('06221001000021');
    expect(res.ean13).toBe('6221001000021');
    expect(res.expiryDate).toBe('2028-06-15');
    expect(res.batchNumber).toBe('B42A');
    expect(res.serialNumber).toBe('SER-001');
    expect(res.isExpired).toBe(false);
  });

  it('resolves DD == 00 to the last day of the month (including leap years)', () => {
    const febLeap = parseGs1Barcode('(01)06221001000014(17)240200(10)LEAP');
    expect(febLeap.expiryDate).toBe('2024-02-29');

    const febNonLeap = parseGs1Barcode('(01)06221001000014(17)250200(10)NONLEAP');
    expect(febNonLeap.expiryDate).toBe('2025-02-28');

    const dec = parseGs1Barcode('(01)06221001000014(17)291100(10)NOV29');
    expect(dec.expiryDate).toBe('2029-11-30');
  });

  it('detects expired batches against localIsoDate()', () => {
    const past = parseGs1Barcode('01062210010000141720010110OLD1');
    expect(past.isGs1).toBe(true);
    expect(past.expiryDate).toBe('2020-01-01');
    expect(past.isExpired).toBe(true);

    const todayStr = localIsoDate();
    const yy = todayStr.slice(2, 4);
    const mm = todayStr.slice(5, 7);
    const dd = todayStr.slice(8, 10);
    const expiresToday = parseGs1Barcode(`(01)06221001000014(17)${yy}${mm}${dd}(10)TODAY`);
    expect(expiresToday.isExpired).toBe(true);
  });

  it('passes through non-GS1 EAN-13 barcodes untouched', () => {
    const res = parseGs1Barcode('6221001000014');
    expect(res).toEqual({
      isGs1: false,
      gtin: '',
      ean13: '6221001000014',
      expiryDate: null,
      batchNumber: '',
      serialNumber: '',
      isExpired: false,
    });
  });

  it('handles GTIN-14 without leading zero by leaving ean13 empty', () => {
    const res = parseGs1Barcode('(01)16221001000011(17)290500(10)CASE1');
    expect(res.isGs1).toBe(true);
    expect(res.gtin).toBe('16221001000011');
    expect(res.ean13).toBe('');
    expect(res.expiryDate).toBe('2029-05-31');
  });
});
