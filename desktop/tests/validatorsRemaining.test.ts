import { describe, expect, it } from 'vitest';
import {
  InvalidIpcArgument,
  validateBackupFilename,
  validateBoolean,
  validateCalibrationPatch,
  validateDeviceName,
  validateLogsArgs,
  validatePortArg,
  validatePrintOptions,
  validateReceiptHtml,
  validateScannerSamples,
} from '../src/ipc/validators';

const refused = (fn: () => unknown) => {
  try {
    fn();
  } catch (e) {
    expect(e).toBeInstanceOf(InvalidIpcArgument);
    return (e as Error).message;
  }
  throw new Error('expected the check to refuse');
};

describe('validateLogsArgs', () => {
  it('defaults to 200 lines when none given', () => {
    expect(validateLogsArgs('backend', undefined)).toEqual({ target: 'backend', lines: 200 });
    expect(validateLogsArgs('desktop', null)).toEqual({ target: 'desktop', lines: 200 });
  });
  it('accepts 1 and 2000, refuses 0 and 2001 and fractions', () => {
    expect(validateLogsArgs('desktop', 1).lines).toBe(1);
    expect(validateLogsArgs('desktop', 2000).lines).toBe(2000);
    for (const bad of [0, 2001, 1.5, '10', NaN]) refused(() => validateLogsArgs('desktop', bad));
  });
  it('refuses an unknown log target', () => {
    refused(() => validateLogsArgs('system', 10));
  });
});

describe('validateBackupFilename', () => {
  it('treats missing or empty as no file', () => {
    expect(validateBackupFilename(undefined)).toBeUndefined();
    expect(validateBackupFilename(null)).toBeUndefined();
    expect(validateBackupFilename('')).toBeUndefined();
  });
  it('keeps a plain name', () => {
    expect(validateBackupFilename('pharmacore-2026-12-09.db')).toBe('pharmacore-2026-12-09.db');
  });
  it('refuses folder separators and dot names (path traversal)', () => {
    for (const bad of ['../x.db', 'a/b.db', 'a\\b.db', '.', '..']) refused(() => validateBackupFilename(bad));
  });
  it('refuses non-text, NUL and over 200 characters', () => {
    refused(() => validateBackupFilename(5));
    refused(() => validateBackupFilename('a\0b'));
    expect(validateBackupFilename('a'.repeat(200))).toHaveLength(200);
    refused(() => validateBackupFilename('a'.repeat(201)));
  });
});

describe('validatePortArg', () => {
  it('defaults to 8000', () => {
    expect(validatePortArg(undefined)).toBe(8000);
    expect(validatePortArg(null)).toBe(8000);
  });
  it('accepts 1..65535 only', () => {
    expect(validatePortArg(1)).toBe(1);
    expect(validatePortArg(65535)).toBe(65535);
    for (const bad of [0, 65536, -1, 80.5, '8000']) refused(() => validatePortArg(bad));
  });
});

describe('validatePrintOptions', () => {
  it('returns an empty object for nothing', () => {
    expect(validatePrintOptions(undefined)).toEqual({});
  });
  it('keeps valid fields and bounds copies to 1..10', () => {
    expect(validatePrintOptions({ deviceName: 'EPSON', copies: 10, paperWidthMm: 58, openDrawer: true })).toEqual({
      deviceName: 'EPSON',
      copies: 10,
      paperWidthMm: 58,
      openDrawer: true,
    });
    for (const bad of [0, 11, 2.5]) refused(() => validatePrintOptions({ copies: bad }));
  });
  it('allows only 58 and 80 mm paper', () => {
    expect(validatePrintOptions({ paperWidthMm: 80 }).paperWidthMm).toBe(80);
    refused(() => validatePrintOptions({ paperWidthMm: 70 }));
  });
  it('margins 0..30 mm inclusive, per side', () => {
    expect(validatePrintOptions({ margins: { leftMm: 0, topMm: 30 } }).margins).toEqual({ leftMm: 0, topMm: 30 });
    for (const bad of [-0.1, 30.1, NaN, Infinity, '5']) refused(() => validatePrintOptions({ margins: { rightMm: bad } }));
  });
  it('refuses a non-object', () => {
    refused(() => validatePrintOptions([1]));
    refused(() => validatePrintOptions('x'));
  });
});

describe('validateReceiptHtml', () => {
  it('accepts text up to 2,000,000 bytes and refuses one byte more', () => {
    expect(validateReceiptHtml('a'.repeat(2_000_000))).toHaveLength(2_000_000);
    refused(() => validateReceiptHtml('a'.repeat(2_000_001)));
  });
  it('measures bytes, not characters', () => {
    refused(() => validateReceiptHtml('ع'.repeat(1_000_001)));
    expect(validateReceiptHtml('ع'.repeat(1_000_000))).toHaveLength(1_000_000);
  });
  it('refuses non-text', () => {
    refused(() => validateReceiptHtml(null));
  });
});

describe('validateCalibrationPatch', () => {
  it('returns an empty patch for nothing', () => {
    expect(validateCalibrationPatch(undefined)).toEqual({});
  });
  it('keeps only the known keys, each in range', () => {
    expect(
      validateCalibrationPatch({ paperWidthMm: 80, horizontalOffsetDots: 64, arabicCodePage: 255, rawMode: false, extra: 1 }),
    ).toEqual({ paperWidthMm: 80, horizontalOffsetDots: 64, arabicCodePage: 255, rawMode: false });
  });
  it('refuses out-of-range offset and code page', () => {
    refused(() => validateCalibrationPatch({ horizontalOffsetDots: 65 }));
    refused(() => validateCalibrationPatch({ horizontalOffsetDots: -1 }));
    refused(() => validateCalibrationPatch({ arabicCodePage: 256 }));
    refused(() => validateCalibrationPatch({ rawMode: 'yes' }));
  });
  it('margins 0..30 and refuses beyond', () => {
    expect(validateCalibrationPatch({ margins: { leftMm: 5 } }).margins).toEqual({ leftMm: 5 });
    refused(() => validateCalibrationPatch({ margins: { bottomMm: 31 } }));
  });
});

describe('validateScannerSamples', () => {
  it('missing means empty list', () => {
    expect(validateScannerSamples(undefined)).toEqual([]);
    expect(validateScannerSamples(null)).toEqual([]);
  });
  it('keeps key and time only', () => {
    expect(validateScannerSamples([{ key: '5', at: 12.5, junk: true }])).toEqual([{ key: '5', at: 12.5 }]);
  });
  it('allows 500 samples and refuses 501', () => {
    const mk = (n: number) => Array.from({ length: n }, (_, i) => ({ key: 'a', at: i }));
    expect(validateScannerSamples(mk(500))).toHaveLength(500);
    refused(() => validateScannerSamples(mk(501)));
  });
  it('refuses bad shapes', () => {
    refused(() => validateScannerSamples('x'));
    refused(() => validateScannerSamples([1]));
    refused(() => validateScannerSamples([{ key: 'a', at: '1' }]));
    refused(() => validateScannerSamples([{ key: 'a', at: Infinity }]));
    refused(() => validateScannerSamples([{ key: 'a'.repeat(33), at: 1 }]));
  });
});

describe('validateBoolean and validateDeviceName', () => {
  it('boolean is strict', () => {
    expect(validateBoolean(true, 'x')).toBe(true);
    expect(validateBoolean(false, 'x')).toBe(false);
    for (const bad of [0, 1, 'true', null, undefined]) refused(() => validateBoolean(bad, 'x'));
  });
  it('device name: empty is none, text kept, 200 max', () => {
    expect(validateDeviceName(undefined)).toBeUndefined();
    expect(validateDeviceName('')).toBeUndefined();
    expect(validateDeviceName('POS-58')).toBe('POS-58');
    refused(() => validateDeviceName('a'.repeat(201)));
    refused(() => validateDeviceName(3));
  });
});
