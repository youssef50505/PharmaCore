/**
 * ESC/POS emulator: decodes a raw thermal-printer byte stream back into a structured
 * document (text lines with their attributes, cuts, drawer kicks, QR codes, barcodes,
 * feeds and raster blocks).
 *
 * This is the "virtual printer" half of the hardware test strategy. Tests build a
 * receipt with `EscPosBuilder`, run the bytes through `emulateEscPos`, and assert on
 * what a real printer would physically do: which lines print, in which alignment,
 * how many feeds, whether the cutter fired, and whether the drawer pulse was sent.
 * It also powers `validateEscPos`, which flags payloads a real printer would render
 * badly (lines wider than the paper, text the code page cannot represent).
 */

import {
  EscPosAlign,
  EscPosBarcodeSymbology,
  EscPosFont,
  EscPosUnderline,
  PaperWidthMm,
  decodeWindows1256,
  geometryFor,
} from './escpos';

export interface EscPosTextLine {
  text: string;
  align: EscPosAlign;
  bold: boolean;
  underline: EscPosUnderline;
  font: EscPosFont;
  scaleX: number;
  scaleY: number;
  codePage: number;
}

export interface EscPosCut {
  mode: 'full' | 'partial';
  /** Number of printed lines before the cutter fired. */
  afterLine: number;
}

export interface EscPosDrawerKick {
  pin: 0 | 1;
  onTime: number;
  offTime: number;
}

export interface EscPosQrCode {
  data: string;
  moduleSize: number;
  errorCorrection: 'L' | 'M' | 'Q' | 'H';
  printed: boolean;
  /** Number of printed lines before this symbol, like EscPosCut.afterLine. */
  afterLine: number;
}

export interface EscPosBarcode {
  symbology: EscPosBarcodeSymbology;
  data: string;
  heightDots: number;
  widthDots: number;
  hri: 'none' | 'above' | 'below' | 'both';
  /** Number of printed lines before this barcode, like EscPosCut.afterLine. */
  afterLine: number;
}

export interface EscPosRasterImage {
  widthDots: number;
  heightDots: number;
  bytes: number;
}

export interface EscPosEmulation {
  initialised: boolean;
  codePage: number;
  lines: EscPosTextLine[];
  cuts: EscPosCut[];
  drawerKicks: EscPosDrawerKick[];
  qrCodes: EscPosQrCode[];
  barcodes: EscPosBarcode[];
  rasterImages: EscPosRasterImage[];
  /** Total line feeds (blank lines included). */
  lineFeeds: number;
  /** Bytes of vertical motion requested in dots (`ESC J`). */
  feedDots: number;
  /** Command bytes the emulator does not model, with their stream offsets. */
  unknown: Array<{ offset: number; byte: number }>;
  warnings: string[];
}

const ALIGN_NAMES: EscPosAlign[] = ['left', 'center', 'right'];

function clampScale(value: number): number {
  const n = Number.isFinite(value) ? Math.floor(value) : 1;
  return Math.min(8, Math.max(1, n));
}

/**
 * Decode an ESC/POS byte stream. Never throws: unmodelled bytes are recorded in
 * `unknown` and skipped so a partially understood stream still yields its text.
 */
export function emulateEscPos(bytes: Buffer): EscPosEmulation {
  const em: EscPosEmulation = {
    initialised: false,
    codePage: 31,
    lines: [],
    cuts: [],
    drawerKicks: [],
    qrCodes: [],
    barcodes: [],
    rasterImages: [],
    lineFeeds: 0,
    feedDots: 0,
    unknown: [],
    warnings: [],
  };

  let align: EscPosAlign = 'left';
  let bold = false;
  let underline: EscPosUnderline = 0;
  let font: EscPosFont = 'A';
  let scaleX = 1;
  let scaleY = 1;
  let hri: EscPosBarcode['hri'] = 'below';
  let barcodeHeight = 80;
  let barcodeWidth = 3;
  let qrData = '';
  let qrModuleSize = 6;
  let qrErrorCorrection: EscPosQrCode['errorCorrection'] = 'M';
  let qrStored = false;

  let lineBytes: number[] = [];

  const currentLine = (text: string): EscPosTextLine => ({
    text,
    align,
    bold,
    underline,
    font,
    scaleX,
    scaleY,
    codePage: em.codePage,
  });

  const flushLine = (): void => {
    em.lines.push(currentLine(decodeWindows1256(Buffer.from(lineBytes))));
    lineBytes = [];
  };

  const resetStyle = (): void => {
    align = 'left';
    bold = false;
    underline = 0;
    font = 'A';
    scaleX = 1;
    scaleY = 1;
  };

  let i = 0;
  while (i < bytes.length) {
    const byte = bytes[i];

    if (byte === 0x1b) {
      const cmd = bytes[i + 1];
      switch (cmd) {
        case 0x40: // ESC @
          em.initialised = true;
          resetStyle();
          i += 2;
          continue;
        case 0x74: // ESC t n — code page
          em.codePage = bytes[i + 2] ?? em.codePage;
          i += 3;
          continue;
        case 0x61: // ESC a n — alignment
          align = ALIGN_NAMES[bytes[i + 2]] ?? 'left';
          i += 3;
          continue;
        case 0x45: // ESC E n — bold
          bold = (bytes[i + 2] ?? 0) !== 0;
          i += 3;
          continue;
        case 0x2d: // ESC - n — underline
          underline = (bytes[i + 2] === 1 ? 1 : bytes[i + 2] === 2 ? 2 : 0) as EscPosUnderline;
          i += 3;
          continue;
        case 0x21: {
          // ESC ! n — font select (bit 0)
          font = ((bytes[i + 2] ?? 0) & 0x01) === 1 ? 'B' : 'A';
          i += 3;
          continue;
        }
        case 0x33: // ESC 3 n — line spacing
          i += 3;
          continue;
        case 0x32: // ESC 2 — default line spacing
          i += 2;
          continue;
        case 0x4a: // ESC J n — feed dots
          em.feedDots += bytes[i + 2] ?? 0;
          i += 3;
          continue;
        case 0x64: // ESC d n — print and feed n lines
          em.lineFeeds += bytes[i + 2] ?? 0;
          i += 3;
          continue;
        case 0x70: {
          // ESC p m t1 t2 — drawer kick
          em.drawerKicks.push({
            pin: (bytes[i + 2] ?? 0) === 1 ? 1 : 0,
            onTime: bytes[i + 3] ?? 0,
            offTime: bytes[i + 4] ?? 0,
          });
          i += 5;
          continue;
        }
        default:
          em.unknown.push({ offset: i, byte: cmd ?? 0 });
          i += 2;
          continue;
      }
    }

    if (byte === 0x1d) {
      const cmd = bytes[i + 1];
      switch (cmd) {
        case 0x21: {
          // GS ! n — size multipliers
          const value = bytes[i + 2] ?? 0;
          scaleX = clampScale(((value >> 4) & 0x07) + 1);
          scaleY = clampScale(((value >> 0) & 0x07) + 1);
          i += 3;
          continue;
        }
        case 0x56: {
          // GS V m [n]
          const m = bytes[i + 2] ?? 0;
          if (m === 65 || m === 66) {
            i += 4;
            em.cuts.push({ mode: m === 66 ? 'partial' : 'full', afterLine: em.lines.length });
            continue;
          }
          i += 3;
          em.cuts.push({ mode: m === 1 ? 'partial' : 'full', afterLine: em.lines.length });
          continue;
        }
        case 0x48: {
          const n = bytes[i + 2] ?? 2;
          hri = n === 0 ? 'none' : n === 1 ? 'above' : n === 3 ? 'both' : 'below';
          i += 3;
          continue;
        }
        case 0x68:
          barcodeHeight = bytes[i + 2] ?? barcodeHeight;
          i += 3;
          continue;
        case 0x77:
          barcodeWidth = bytes[i + 2] ?? barcodeWidth;
          i += 3;
          continue;
        case 0x6b: {
          // GS k m <len> <data> — 1D barcode
          const m = bytes[i + 2] ?? 0;
          const length = bytes[i + 3] ?? 0;
          const body = bytes.subarray(i + 4, i + 4 + length);
          const symbology: EscPosBarcodeSymbology = m === 67 ? 'EAN13' : m === 73 ? 'CODE128' : 'CODE39';
          let data = body.toString('latin1');
          if (symbology === 'CODE128') {
            data = data.replace(/\{B/, '').replace(/\0+$/, '');
          }
          em.barcodes.push({
            symbology,
            data,
            heightDots: barcodeHeight,
            widthDots: barcodeWidth,
            hri,
            afterLine: em.lines.length,
          });
          i += 4 + length;
          continue;
        }
        case 0x28: {
          // GS ( k pL pH cn fn ...
          const pL = bytes[i + 3] ?? 0;
          const pH = bytes[i + 4] ?? 0;
          const total = pL + (pH << 8);
          const block = bytes.subarray(i + 5, i + 5 + total);
          const cn = block[0];
          const fn = block[1];
          if (cn === 0x31 && fn === 0x41) {
            // QR model (model 2 is the only one printers accept for receipts)
            i += 5 + total;
            continue;
          }
          if (cn === 0x31 && fn === 0x43) {
            qrModuleSize = block[2] ?? qrModuleSize;
            i += 5 + total;
            continue;
          }
          if (cn === 0x31 && fn === 0x45) {
            const level = block[2] ?? 49;
            qrErrorCorrection = level === 48 ? 'L' : level === 50 ? 'Q' : level === 51 ? 'H' : 'M';
            i += 5 + total;
            continue;
          }
          if (cn === 0x31 && fn === 0x50) {
            qrData = block.subarray(3).toString('utf-8');
            qrStored = true;
            i += 5 + total;
            continue;
          }
          if (cn === 0x31 && fn === 0x51) {
            em.qrCodes.push({
              data: qrData,
              moduleSize: qrModuleSize,
              errorCorrection: qrErrorCorrection,
              printed: true,
              afterLine: em.lines.length,
            });
            qrStored = false;
            i += 5 + total;
            continue;
          }
          em.unknown.push({ offset: i, byte: cmd });
          i += 5 + total;
          continue;
        }
        case 0x76: {
          // GS v 0 m xL xH yL yH <data>
          if ((bytes[i + 2] ?? 0) !== 0x30) {
            em.unknown.push({ offset: i, byte: cmd });
            i += 2;
            continue;
          }
          const widthBytes = (bytes[i + 4] ?? 0) + ((bytes[i + 5] ?? 0) << 8);
          const heightDots = (bytes[i + 6] ?? 0) + ((bytes[i + 7] ?? 0) << 8);
          const size = widthBytes * heightDots;
          em.rasterImages.push({ widthDots: widthBytes * 8, heightDots, bytes: size });
          i += 8 + size;
          continue;
        }
        default:
          em.unknown.push({ offset: i, byte: cmd ?? 0 });
          i += 2;
          continue;
      }
    }

    if (byte === 0x0a) {
      flushLine();
      em.lineFeeds += 1;
      i += 1;
      continue;
    }

    lineBytes.push(byte);
    i += 1;
  }

  if (lineBytes.length > 0) {
    flushLine();
    em.warnings.push('Stream ended without a final line feed; the last line is buffered, not printed.');
  }

  if (qrStored) {
    em.warnings.push('QR code data was stored but never printed (missing GS ( k 31 51).');
  }

  return em;
}

/** The printed text of an emulated stream, one entry per printed line. */
export function emulatedText(em: EscPosEmulation): string[] {
  return em.lines.map((line) => line.text);
}

/**
 * Report what a real printer would render badly for the given paper width:
 * lines wider than the printable area and unexpected command bytes. Use
 * `unmappableCharacters` from ./escpos to catch text the Arabic code page cannot
 * represent before it ever reaches the printer.
 */
export function validateEscPos(
  em: EscPosEmulation,
  options: { paperWidthMm?: PaperWidthMm } = {}
): string[] {
  const issues: string[] = [];
  const paperWidthMm: PaperWidthMm = options.paperWidthMm === 58 ? 58 : 80;
  const geometry = geometryFor(paperWidthMm);

  em.lines.forEach((line, index) => {
    const baseColumns = line.font === 'B' ? geometry.columnsFontB : geometry.columnsFontA;
    const available = Math.floor(baseColumns / clampScale(line.scaleX));
    if (line.text.length > available) {
      issues.push(
        `Line ${index + 1} is ${line.text.length} columns, wider than the ${available} printable columns of ${paperWidthMm}mm paper.`
      );
    }
  });

  if (em.unknown.length > 0) {
    issues.push(`${em.unknown.length} command byte(s) in the stream are not modelled by the emulator.`);
  }

  return issues;
}
