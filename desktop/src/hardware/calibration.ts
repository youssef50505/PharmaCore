/**
 * Printer calibration: the per-terminal hardware profile plus the calibration slip
 * that proves it on real paper.
 *
 * Paper width alone is not enough at the counter. Cheap 80mm mechanisms drift a
 * millimetre or two, the platen's left dead zone varies between batches, and a slip
 * that loses its right-hand column (the price column) is a daily irritation. So the
 * profile stores the paper width and the four gutters the operator measures on a
 * printed slip, and the slip itself is built to be measured: a millimetre ruler, a
 * 20mm reference square, edge frames and alignment marks.
 *
 * The profile lives in its own JSON file under the app's user-data directory rather
 * than in desktop-config.json, so calibration can change without touching the engine
 * configuration (and without a config migration).
 */

import fs from 'node:fs';
import path from 'node:path';
import {
  CODE_PAGE_WPC1256,
  EscPosBuilder,
  PaperWidthMm,
  columnsFor,
  geometryFor,
} from './escpos';
import { DEFAULT_RECEIPT_MARGINS, ReceiptMargins, normalizeMargins, receiptPrintableWidthMm } from './printer';

export const CALIBRATION_FILE_NAME = 'printer-calibration.json';

/** Maximum horizontal correction the profile allows, in printer dots (1/203 inch). */
export const MAX_OFFSET_DOTS = 64;

export interface PrinterCalibration {
  paperWidthMm: PaperWidthMm;
  margins: ReceiptMargins;
  /** Left-edge drift correction in dots, 0-64. */
  horizontalOffsetDots: number;
  /** Character code table number the printer uses for Windows-1256. */
  arabicCodePage: number;
  /** Print receipts as raw ESC/POS bytes instead of the Chromium HTML path. */
  rawMode: boolean;
  /** ISO timestamp of the last save, absent on a default profile. */
  updatedAt?: string;
}

export const DEFAULT_PRINTER_CALIBRATION: PrinterCalibration = {
  paperWidthMm: 80,
  margins: { ...DEFAULT_RECEIPT_MARGINS },
  horizontalOffsetDots: 0,
  arabicCodePage: CODE_PAGE_WPC1256,
  rawMode: false,
};

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, Math.round(n)));
}

/** Accepts anything that came off disk or out of a form and returns a valid profile. */
export function normalizeCalibration(input?: Partial<PrinterCalibration> | null): PrinterCalibration {
  return {
    paperWidthMm: input?.paperWidthMm === 58 ? 58 : 80,
    margins: normalizeMargins(input?.margins),
    horizontalOffsetDots: clampInt(input?.horizontalOffsetDots, 0, MAX_OFFSET_DOTS, 0),
    arabicCodePage: clampInt(input?.arabicCodePage, 0, 255, CODE_PAGE_WPC1256),
    rawMode: Boolean(input?.rawMode),
    ...(input?.updatedAt ? { updatedAt: String(input.updatedAt) } : {}),
  };
}

export function calibrationFilePath(userDataDir: string): string {
  return path.join(userDataDir, CALIBRATION_FILE_NAME);
}

export interface LoadedCalibration {
  calibration: PrinterCalibration;
  source: 'file' | 'default';
  /** Present when a file existed but could not be used. */
  warning?: string;
}

/** Read the profile, falling back to defaults instead of failing a print. */
export function loadCalibration(userDataDir: string): LoadedCalibration {
  const filePath = calibrationFilePath(userDataDir);
  try {
    const raw = fs.readFileSync(filePath, 'utf-8');
    const parsed = JSON.parse(raw) as Partial<PrinterCalibration>;
    return { calibration: normalizeCalibration(parsed), source: 'file' };
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code === 'ENOENT') {
      return { calibration: { ...DEFAULT_PRINTER_CALIBRATION, margins: { ...DEFAULT_RECEIPT_MARGINS } }, source: 'default' };
    }
    const message = err instanceof Error ? err.message : String(err);
    return {
      calibration: { ...DEFAULT_PRINTER_CALIBRATION, margins: { ...DEFAULT_RECEIPT_MARGINS } },
      source: 'default',
      warning: `Printer calibration file could not be read (${message}); defaults are in use.`,
    };
  }
}

/**
 * Persist the profile atomically: a crash mid-write must never leave a half-written
 * calibration file that changes how every receipt prints.
 */
export function saveCalibration(
  userDataDir: string,
  input: Partial<PrinterCalibration>,
  now = new Date()
): PrinterCalibration {
  const calibration = normalizeCalibration({ ...input, updatedAt: now.toISOString() });
  const filePath = calibrationFilePath(userDataDir);
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmpPath = `${filePath}.${process.pid}.tmp`;
  fs.writeFileSync(tmpPath, `${JSON.stringify(calibration, null, 2)}\n`, 'utf-8');
  fs.renameSync(tmpPath, filePath);
  return calibration;
}

export interface CalibrationSlipContext {
  appVersion: string;
  now?: Date;
  printerName?: string;
}

function rulerTicks(printableWidthMm: number): string {
  const ticks: string[] = [];
  const total = Math.max(10, Math.floor(printableWidthMm));
  for (let mm = 0; mm <= total; mm += 1) {
    const major = mm % 10 === 0;
    const height = major ? 4 : mm % 5 === 0 ? 3 : 2;
    const label = major ? `<span style="position:absolute;top:4.2mm;left:${mm}mm;font-size:7px;transform:translateX(-50%);">${mm}</span>` : '';
    ticks.push(
      `<span style="position:absolute;left:${mm}mm;bottom:0;width:0.2mm;height:${height}mm;background:#000;"></span>${label}`
    );
  }
  return `<div style="position:relative;height:6mm;width:${total}mm;border-bottom:0.2mm solid #000;">${ticks.join('')}</div>`;
}

/**
 * The slip the operator prints first on a new terminal: measure the gutters with a
 * ruler, then enter the values in Desktop Settings -> Hardware -> Calibration.
 */
export function buildCalibrationSlipHtml(
  calibration: PrinterCalibration,
  context: CalibrationSlipContext
): string {
  const profile = normalizeCalibration(calibration);
  const now = context.now ?? new Date();
  const stamp = now.toISOString().replace('T', ' ').slice(0, 19);
  const printable = receiptPrintableWidthMm(profile.paperWidthMm, profile.margins);
  const paper = profile.paperWidthMm;

  return `<div style="width:${paper}mm;font-size:${paper === 58 ? '10px' : '11px'};line-height:1.4;color:#000;">
  <div style="text-align:center;border-bottom:0.3mm dashed #000;padding-bottom:4px;margin-bottom:5px;">
    <div style="font-size:${paper === 58 ? '13px' : '15px'};font-weight:800;">PharmaCore ERP</div>
    <div style="font-weight:700;">معايرة الطابعة / Printer Calibration</div>
    <div style="font-size:9px;">${paper}mm · margins ${profile.margins.leftMm}/${profile.margins.rightMm}mm · v${context.appVersion}</div>
  </div>

  <div style="border:0.25mm solid #000;padding:2mm 1.5mm;">
    <div style="font-weight:700;margin-bottom:2px;">1. هوامش / Gutters</div>
    <div style="font-size:9px;margin-bottom:2px;">Measure the blank band on each side and enter it in Settings.</div>
    ${rulerTicks(printable)}
    <div style="display:flex;justify-content:space-between;font-size:8px;margin-top:1px;">
      <span>L ${profile.margins.leftMm}mm</span>
      <span>${printable}mm printable</span>
      <span>R ${profile.margins.rightMm}mm</span>
    </div>
  </div>

  <div style="border:0.25mm solid #000;padding:2mm 1.5mm;margin-top:4px;">
    <div style="font-weight:700;margin-bottom:2px;">2. مقياس 20 مم / 20mm Scale</div>
    <div style="width:20mm;height:20mm;border:0.3mm solid #000;"></div>
    <div style="font-size:8px;margin-top:2px;">If this square is not 20mm, the printer's vertical feed scale is off.</div>
  </div>

  <div style="margin-top:4px;">
    <div style="font-weight:700;margin-bottom:2px;">3. المحاذاة / Alignment</div>
    <div style="text-align:left;">&lt;-- LEFT / يسار</div>
    <div style="text-align:center;">CENTER / وسط</div>
    <div style="text-align:right;">RIGHT / يمين --&gt;</div>
  </div>

  <div style="border-top:0.3mm dashed #000;margin-top:4px;padding-top:3px;">
    <div style="font-weight:700;">4. نص عربي وإنجليزي / Sample text</div>
    <div>صيدلية النور — بنادول إكسترا 24 قرص</div>
    <div>Al Nour Pharmacy — Panadol Extra 24 Tabs</div>
    <div style="font-family:Consolas,monospace;">0123456789 · 235.00 EGP · ${stamp}</div>
  </div>

  <div style="text-align:center;border-top:0.3mm dashed #000;margin-top:4px;padding-top:3px;font-size:9px;">
    <div>الطابعة / Printer: ${context.printerName || 'System default'}</div>
    <div>code page ${profile.arabicCodePage} · offset ${profile.horizontalOffsetDots} dots</div>
    <div>احتفظ بالورقة للمراجعة / Keep this slip for the hardware pilot record</div>
  </div>
</div>`;
}

/**
 * The same calibration slip as raw ESC/POS bytes, for terminals switched to the raw
 * path. Everything is column-based, so it stays measurable on both paper widths.
 */
export function buildCalibrationSlipEscPos(
  calibration: PrinterCalibration,
  context: CalibrationSlipContext
): Buffer {
  const profile = normalizeCalibration(calibration);
  const now = context.now ?? new Date();
  const stamp = now.toISOString().replace('T', ' ').slice(0, 19);
  const columns = columnsFor(profile.paperWidthMm);
  const builder = new EscPosBuilder({ paperWidthMm: profile.paperWidthMm, codePage: profile.arabicCodePage });

  const rule = (char = '-') => builder.line(char.repeat(columns));
  // Every line is truncated to the printable column count: a raw slip that wraps
  // destroys the ruler it is supposed to be measured with.
  const fit = (text: string): string => (text.length > columns ? text.slice(0, columns) : text);

  builder
    .selectCodePage(profile.arabicCodePage)
    .align('center')
    .bold(true)
    .style({ width: 2, height: 2 })
    .line('PharmaCore ERP')
    .bold(false)
    .style({ width: 1, height: 1 })
    .line(fit('معايرة الطابعة / Calibration'))
    .align('left')
    .line(fit(`${profile.paperWidthMm}mm margins ${profile.margins.leftMm}/${profile.margins.rightMm}mm v${context.appVersion}`))
    .rule();

  // Column ruler: a tick per column, numbered every five columns.
  const tickChars = Array.from({ length: columns }, (_unused, index) => ((index + 1) % 5 === 0 ? '+' : '|'));
  const numberRow = new Array<string>(columns).fill(' ');
  for (let column = 5; column <= columns; column += 5) {
    const label = String(column);
    const start = Math.max(0, column - label.length);
    for (let offset = 0; offset < label.length && start + offset < columns; offset += 1) {
      numberRow[start + offset] = label[offset];
    }
  }
  builder.line(tickChars.join('')).line(numberRow.join(''));
  rule();

  builder
    .line(fit('1. Gutters / الهوامش'))
    .line(fit(`   L ${profile.margins.leftMm}mm   R ${profile.margins.rightMm}mm`))
    .line(fit('2. 20mm scale block / مقياس 20 مم'))
    .line(fit('#'.repeat(Math.max(1, Math.min(columns, Math.round(columns / 2))))))
    .line(fit('3. Alignment / المحاذاة'))
    .align('left')
    .line(fit('<-- LEFT / يسار'))
    .align('center')
    .line(fit('CENTER / وسط'))
    .align('right')
    .line(fit('RIGHT / يمين -->'))
    .align('left')
  builder
    .line(fit('4. Arabic + English sample:'))
    .line(fit(profile.paperWidthMm === 58 ? 'صيدلية النور - بنادول' : 'صيدلية النور - بنادول إكسترا 24 قرص'))
    .line(fit('Al Nour Pharmacy - Panadol 24 Tabs'))
    .line(fit('0123456789 - 235.00 EGP'))
    .line(fit(stamp))
    .line(fit(`Printer: ${context.printerName || 'System default'}`))
    .line(fit(`code page ${profile.arabicCodePage} - offset ${profile.horizontalOffsetDots}`))
    .align('center')
    .qrCode(`PHARMACORE-CAL|${profile.paperWidthMm}|${profile.margins.leftMm}|${profile.margins.rightMm}|${stamp}`, {
      moduleSize: profile.paperWidthMm === 58 ? 4 : 6,
    })
    .line(fit('Keep this slip for the pilot record'))
    .cut('full');

  return builder.build();
}

/** One-line summaries for logs, the diagnostics bundle and the pilot checklist. */
export function describeCalibration(calibration: PrinterCalibration): string[] {
  const profile = normalizeCalibration(calibration);
  const geometry = geometryFor(profile.paperWidthMm);
  return [
    `Paper: ${profile.paperWidthMm}mm (${receiptPrintableWidthMm(profile.paperWidthMm, profile.margins)}mm printable, ${geometry.columnsFontA} font-A columns)`,
    `Gutters: left ${profile.margins.leftMm}mm, right ${profile.margins.rightMm}mm, top ${profile.margins.topMm}mm, bottom ${profile.margins.bottomMm}mm`,
    `Horizontal offset: ${profile.horizontalOffsetDots} dots`,
    `Arabic code page: ${profile.arabicCodePage}`,
    `Print path: ${profile.rawMode ? 'raw ESC/POS' : 'HTML via Chromium print'}`,
    `Updated: ${profile.updatedAt || 'never (defaults)'}`,
  ];
}
