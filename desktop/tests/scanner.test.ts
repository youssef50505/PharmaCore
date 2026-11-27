import { describe, expect, it } from 'vitest';
import {
  DEFAULT_WEDGE_OPTIONS,
  WedgeScannerBuffer,
  diagnoseWedge,
  gtinCheckDigit,
  isValidGtin,
  normalizeScanText,
  parseGs1Scan,
  repairArabicKeyboardLayout,
} from '../src/hardware/scanner';

const FNC1 = '\x1d';
const GTIN = '06221034030014';

describe('GS1 2D scanner payload parsing', () => {
  it('parses a raw DataMatrix stream with FNC1 separators into GTIN, expiry, batch and serial', () => {
    const raw = `01${GTIN}17${'270331'}10BATCH7${FNC1}21SN12345`;

    const scan = parseGs1Scan(raw, { today: '2026-11-27' });

    expect(scan.isGs1).toBe(true);
    expect(scan.gtin).toBe(GTIN);
    expect(scan.ean13).toBe('6221034030014');
    expect(scan.expiryDate).toBe('2027-03-31');
    expect(scan.batchNumber).toBe('BATCH7');
    expect(scan.serialNumber).toBe('SN12345');
    expect(scan.isExpired).toBe(false);
    expect(scan.checkDigitValid).toBe(true);
    expect(scan.warnings).toEqual([]);
  });

  it('strips the AIM symbology prefix and parses the parenthesised human-readable form', () => {
    const prefixed = parseGs1Scan(`]d2` + `01${GTIN}17${'270331'}10BATCH7`, { today: '2026-11-27' });
    expect(prefixed.normalized.startsWith('01')).toBe(true);
    expect(prefixed.gtin).toBe(GTIN);

    const parens = parseGs1Scan(`(01)${GTIN}(17)270331(10)BATCH7(21)SN12345`, { today: '2026-11-27' });
    expect(parens.isGs1).toBe(true);
    expect(parens.gtin).toBe(GTIN);
    expect(parens.expiryDate).toBe('2027-03-31');
    expect(parens.batchNumber).toBe('BATCH7');
    expect(parens.serialNumber).toBe('SN12345');
  });

  it('flags an expired pack and treats day 00 as the last day of the month', () => {
    const expired = parseGs1Scan(`01${GTIN}17${'261100'}10B1`, { today: '2026-11-27' });
    expect(expired.expiryDate).toBe('2026-11-30');
    expect(expired.isExpired).toBe(false);

    const past = parseGs1Scan(`01${GTIN}17${'261031'}10B1`, { today: '2026-11-27' });
    expect(past.expiryDate).toBe('2026-10-31');
    expect(past.isExpired).toBe(true);
  });

  it('validates the GTIN-14 check digit and warns instead of silently accepting a damaged label', () => {
    expect(gtinCheckDigit('0622103403001')).toBe(4);
    expect(isValidGtin(GTIN)).toBe(true);
    expect(isValidGtin('06221034030019')).toBe(false);

    const damaged = parseGs1Scan(`01${'06221034030019'}17${'270331'}`, { today: '2026-11-27' });
    expect(damaged.checkDigitValid).toBe(false);
    expect(damaged.warnings.join(' ')).toContain('check digit');
  });

  it('falls back to a plain EAN-13 and rejects junk without throwing', () => {
    const ean = parseGs1Scan('6221034030019');
    expect(ean.isGs1).toBe(false);
    expect(ean.ean13).toBe('6221034030019');

    const junk = parseGs1Scan('not-a-barcode');
    expect(junk.isGs1).toBe(false);
    expect(junk.warnings.join(' ')).toContain('Not a GS1 payload');

    const empty = parseGs1Scan('');
    expect(empty.isGs1).toBe(false);
    expect(empty.warnings.join(' ')).toContain('Empty scan payload');
  });

  it('normalises Arabic-Indic digits and repairs Windows Arabic layout damage', () => {
    expect(normalizeScanText('٠١٠٦٢٢١٠٣٤٠٣٠٠١٢')).toBe('0106221034030012');
    expect(repairArabicKeyboardLayout('شب')).toBe('af');
    expect(repairArabicKeyboardLayout('plain ascii')).toBe('plain ascii');

    const arabicLayout = parseGs1Scan(`01${GTIN}17${'270331'}10${'شب'}${FNC1}`, { today: '2026-11-27' });
    expect(arabicLayout.batchNumber).toBe('af');
    expect(arabicLayout.warnings.join(' ')).toContain('Arabic-layout');
  });
});

describe('HID keyboard-wedge burst detection', () => {
  const fast = (buffer: WedgeScannerBuffer, payload: string, startAt = 0, gapMs = 8) => {
    const results = [];
    let at = startAt;
    for (const key of payload) {
      results.push(buffer.feed(key, at));
      at += gapMs;
    }
    results.push(buffer.feed('Enter', at));
    return results;
  };

  it('turns a fast keystroke burst into one scan event', () => {
    const buffer = new WedgeScannerBuffer();
    const results = fast(buffer, `01${GTIN}`);

    expect(results.slice(0, -1).every((result) => result.type === 'buffered')).toBe(true);
    const last = results[results.length - 1];
    expect(last).toMatchObject({ type: 'scan', raw: `01${GTIN}`, durationMs: 16 * 8, keystrokes: 16 });
    expect((last as { samples: Array<{ key: string; at: number }> }).samples).toHaveLength(16);
    expect(buffer.pending).toBe('');
  });

  it('splits bursts on a human-length pause instead of gluing two scans together', () => {
    const buffer = new WedgeScannerBuffer();
    buffer.feed('A', 0);
    buffer.feed('B', 10);
    // 400ms pause: far longer than the 60ms scanner gap, so this starts a new burst.
    buffer.feed('C', 410);
    buffer.feed('D', 420);

    expect(buffer.pending).toBe('CD');
  });

  it('rejects fragments that are too short or too slow to be a scan', () => {
    const buffer = new WedgeScannerBuffer();
    expect(buffer.feed('A', 0).type).toBe('buffered');
    expect(buffer.feed('Enter', 10)).toEqual({ type: 'rejected', raw: 'A', reason: 'too-short' });

    const slow = new WedgeScannerBuffer({ maxBurstDurationMs: 50 });
    slow.feed('A', 0);
    slow.feed('B', 20);
    slow.feed('C', 40);
    slow.feed('D', 60);
    expect(slow.feed('Enter', 80)).toEqual({ type: 'rejected', raw: 'ABCD', reason: 'too-slow' });
  });

  it('suppresses a duplicate scan of the same pack inside the debounce window', () => {
    const buffer = new WedgeScannerBuffer({ duplicateWindowMs: 1500 });
    const first = fast(buffer, '6221034030019', 0);
    expect(first[first.length - 1].type).toBe('scan');

    const repeat = fast(buffer, '6221034030019', 300);
    expect(repeat[repeat.length - 1]).toEqual({ type: 'duplicate', raw: '6221034030019' });

    const later = fast(buffer, '6221034030019', 5000);
    expect(later[later.length - 1].type).toBe('scan');
  });

  it('uses the configured terminators and ignores an empty terminator press', () => {
    const buffer = new WedgeScannerBuffer({ terminators: ['Tab'] });
    expect(buffer.feed('Enter', 0).type).toBe('buffered');
    buffer.reset();
    expect(buffer.feed('Tab', 0)).toEqual({ type: 'rejected', raw: '', reason: 'too-short' });
    expect(DEFAULT_WEDGE_OPTIONS.terminators).toContain('Enter');
  });
});

describe('Scanner diagnostics for the hardware panel', () => {
  const trace = (payload: string, gapMs: number) =>
    [...payload].map((key, index) => ({ key, at: 1000 + index * gapMs }));

  it('recognises a machine-speed GS1 burst and reports the timing', () => {
    const payload = `01${GTIN}17${'270331'}10B1`;
    const diagnostics = diagnoseWedge(trace(payload, 6), { today: '2026-11-27' });

    expect(diagnostics.looksLikeScanner).toBe(true);
    expect(diagnostics.keystrokes).toBe(payload.length);
    expect(diagnostics.averageGapMs).toBe(6);
    expect(diagnostics.charsPerSecond).toBeGreaterThan(100);
    expect(diagnostics.scan.isGs1).toBe(true);
    expect(diagnostics.verdict).toContain('Scanner detected');
  });

  it('reports human typing and non-GS1 payloads separately', () => {
    const human = diagnoseWedge(trace(`01${GTIN}`, 220), { today: '2026-11-27' });
    expect(human.looksLikeScanner).toBe(false);
    expect(human.verdict).toContain('looks human');

    const notGs1 = diagnoseWedge(trace('6221034030019', 5));
    expect(notGs1.looksLikeScanner).toBe(true);
    expect(notGs1.scan.isGs1).toBe(false);
    expect(notGs1.verdict).toContain('not GS1');

    const nothing = diagnoseWedge([]);
    expect(nothing.keystrokes).toBe(0);
    expect(nothing.verdict).toContain('No keystrokes captured');
  });
});
