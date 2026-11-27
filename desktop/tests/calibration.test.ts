import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  CALIBRATION_FILE_NAME,
  DEFAULT_PRINTER_CALIBRATION,
  buildCalibrationSlipEscPos,
  buildCalibrationSlipHtml,
  calibrationFilePath,
  describeCalibration,
  loadCalibration,
  normalizeCalibration,
  saveCalibration,
} from '../src/hardware/calibration';
import { emulateEscPos, emulatedText, validateEscPos } from '../src/hardware/escposEmulator';

let dir = '';

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-cal-'));
});

afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

describe('Printer calibration profile', () => {
  it('clamps every field a form or an old file could get wrong', () => {
    expect(
      normalizeCalibration({
        paperWidthMm: 58,
        margins: { leftMm: -3, rightMm: 40, topMm: 1.25, bottomMm: 0 },
        horizontalOffsetDots: 900,
        arabicCodePage: -7,
        rawMode: true,
        updatedAt: '2026-11-27T10:00:00.000Z',
      })
    ).toEqual({
      paperWidthMm: 58,
      margins: { leftMm: 0, rightMm: 15, topMm: 1.3, bottomMm: 0 },
      horizontalOffsetDots: 64,
      arabicCodePage: 0,
      rawMode: true,
      updatedAt: '2026-11-27T10:00:00.000Z',
    });

    expect(normalizeCalibration({ paperWidthMm: 80 }).paperWidthMm).toBe(80);
    expect(normalizeCalibration({ paperWidthMm: 210 as unknown as 80 }).paperWidthMm).toBe(80);
    expect(normalizeCalibration(null)).toEqual(DEFAULT_PRINTER_CALIBRATION);
  });

  it('returns defaults when no calibration file exists yet', () => {
    const loaded = loadCalibration(dir);
    expect(loaded.source).toBe('default');
    expect(loaded.warning).toBeUndefined();
    expect(loaded.calibration.paperWidthMm).toBe(80);
    expect(loaded.calibration.rawMode).toBe(false);
  });

  it('survives a corrupt calibration file instead of failing a print', () => {
    fs.writeFileSync(calibrationFilePath(dir), '{ not json', 'utf-8');
    const loaded = loadCalibration(dir);
    expect(loaded.source).toBe('default');
    expect(loaded.warning).toContain('could not be read');
    expect(loaded.calibration).toEqual(DEFAULT_PRINTER_CALIBRATION);
  });

  it('saves atomically, stamps the update time, and round-trips', () => {
    const saved = saveCalibration(
      dir,
      { paperWidthMm: 58, margins: { leftMm: 1.5, rightMm: 2 } },
      new Date('2026-11-27T12:00:00.000Z')
    );

    expect(saved.updatedAt).toBe('2026-11-27T12:00:00.000Z');
    expect(saved.margins).toEqual({ leftMm: 1.5, rightMm: 2, topMm: 0, bottomMm: 0 });

    const files = fs.readdirSync(dir);
    expect(files).toEqual([CALIBRATION_FILE_NAME]);

    const loaded = loadCalibration(dir);
    expect(loaded.source).toBe('file');
    expect(loaded.calibration).toEqual(saved);
  });
});

describe('Calibration slip', () => {
  const context = { appVersion: '2.0.0', now: new Date('2026-11-27T12:34:56.000Z'), printerName: 'XP-80C' };

  it('prints a measurable HTML slip: ruler, 20mm square, alignment marks and sample text', () => {
    const html = buildCalibrationSlipHtml(
      { ...DEFAULT_PRINTER_CALIBRATION, margins: { leftMm: 2, rightMm: 2, topMm: 0, bottomMm: 0 } },
      context
    );

    expect(html).toContain('width:80mm');
    expect(html).toContain('Printer Calibration');
    expect(html).toContain('76mm printable');
    expect(html).toContain('L 2mm');
    expect(html).toContain('R 2mm');
    expect(html).toContain('width:20mm;height:20mm');
    expect(html).toContain('LEFT / يسار');
    expect(html).toContain('CENTER / وسط');
    expect(html).toContain('RIGHT / يمين');
    expect(html).toContain('صيدلية النور');
    expect(html).toContain('XP-80C');
    expect(html).toContain('2026-11-27 12:34:56');
  });

  it('builds a raw ESC/POS slip that decodes cleanly on both paper widths', () => {
    for (const paperWidthMm of [80, 58] as const) {
      const bytes = buildCalibrationSlipEscPos({ ...DEFAULT_PRINTER_CALIBRATION, paperWidthMm }, context);
      const em = emulateEscPos(bytes);
      const text = emulatedText(em);

      expect(text).toContain('PharmaCore ERP');
      expect(text.some((line) => line.includes('Calibration'))).toBe(true);
      expect(text.some((line) => line.startsWith('1. Gutters'))).toBe(true);
      expect(text.some((line) => line.startsWith('<-- LEFT'))).toBe(true);
      expect(text.some((line) => line.startsWith('CENTER'))).toBe(true);
      expect(text.some((line) => line.startsWith('RIGHT'))).toBe(true);
      expect(em.qrCodes).toHaveLength(1);
      expect(em.qrCodes[0].data).toContain('PHARMACORE-CAL');
      expect(em.cuts).toHaveLength(1);

      // The ruler row is exactly the printable column count and never wraps.
      const ruler = text.find((line) => line.startsWith('|') || line.startsWith('+'));
      expect(ruler).toBeDefined();
      expect(ruler!.length).toBe(paperWidthMm === 58 ? 32 : 48);

      expect(validateEscPos(em, { paperWidthMm })).toEqual([]);
    }
  });

  it('describes the profile in one line per fact for logs and the pilot record', () => {
    const lines = describeCalibration({
      paperWidthMm: 58,
      margins: { leftMm: 1, rightMm: 1, topMm: 0, bottomMm: 0 },
      horizontalOffsetDots: 8,
      arabicCodePage: 20,
      rawMode: true,
      updatedAt: '2026-11-27T10:00:00.000Z',
    });

    expect(lines[0]).toBe('Paper: 58mm (56mm printable, 32 font-A columns)');
    expect(lines[1]).toBe('Gutters: left 1mm, right 1mm, top 0mm, bottom 0mm');
    expect(lines[2]).toBe('Horizontal offset: 8 dots');
    expect(lines[3]).toBe('Arabic code page: 20');
    expect(lines[4]).toBe('Print path: raw ESC/POS');
    expect(lines[5]).toContain('2026-11-27T10:00:00.000Z');
  });
});
