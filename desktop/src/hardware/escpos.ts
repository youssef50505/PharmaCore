/**
 * ESC/POS command builder for thermal receipt printers (Epson-compatible command set).
 *
 * The builder produces raw byte streams that can be sent straight to a Windows spooler
 * (`printRawEscPos` in ./printer) or to a Unix `lp -o raw` queue. Keeping byte
 * construction pure and dependency-free is what makes the printing contract testable
 * without hardware: `./escposEmulator` decodes the same bytes back into a document.
 *
 * Paper geometry follows the Epson TM / Xprinter family defaults: an 80mm roll has
 * 72mm printable width (48 columns in font A, 64 in font B), a 58mm roll has 48mm
 * printable width (32 columns in font A, 42 in font B).
 */

export const ESC = 0x1b;
export const GS = 0x1d;
export const LF = 0x0a;

export type PaperWidthMm = 80 | 58;
export type EscPosAlign = 'left' | 'center' | 'right';
export type EscPosUnderline = 0 | 1 | 2;
export type EscPosBarcodeSymbology = 'EAN13' | 'CODE128' | 'CODE39';

/** Font A is the default 12x24 dot font, font B the condensed 9x17 dot font. */
export type EscPosFont = 'A' | 'B';

const ALIGN_CODE: Record<EscPosAlign, number> = { left: 0, center: 1, right: 2 };

/**
 * Character code tables differ between firmware families. Arabic receipts need
 * Windows-1256; the table number is vendor specific, so callers pass the number
 * their printer manual documents (Epson TM family = 31, most Xprinter / Goojprt
 * clones = 20).
 */
export const CODE_PAGE_WPC1256 = 31;
export const CODE_PAGE_WPC1256_CLONE = 20;
export const CODE_PAGE_PC437 = 0;
export const CODE_PAGE_WPC1252 = 16;

const CP1256_CHARSET = 'windows-1256';

interface CodePageTables {
  toByte: Map<string, number>;
  fromByte: string[];
}

let codePageCache: CodePageTables | null = null;

function loadCodePageTables(): CodePageTables {
  if (codePageCache) return codePageCache;

  const fromByte: string[] = [];
  const toByte = new Map<string, number>();

  let decoder: TextDecoder | null = null;
  try {
    decoder = new TextDecoder(CP1256_CHARSET);
  } catch {
    decoder = null;
  }

  for (let byte = 0; byte < 256; byte += 1) {
    const char = decoder ? decoder.decode(Uint8Array.of(byte)) : String.fromCharCode(byte);
    // Undefined code points decode to U+FFFD and cannot be encoded back.
    fromByte.push(char === '\ufffd' ? '' : char);
    if (char !== '\ufffd' && !toByte.has(char) && byte >= 0x20) {
      toByte.set(char, byte);
    }
  }

  codePageCache = { toByte, fromByte };
  return codePageCache;
}

/** Windows-1256 (Arabic) encoder. Characters outside the code page become `?`. */
export function encodeWindows1256(text: string): Buffer {
  const { toByte } = loadCodePageTables();
  const bytes: number[] = [];
  for (const char of text) {
    const mapped = toByte.get(char);
    bytes.push(mapped === undefined ? 0x3f : mapped);
  }
  return Buffer.from(bytes);
}

/**
 * Characters of `text` that Windows-1256 cannot represent. They print as `?`, which
 * on a receipt means a mangled product name, so callers warn before printing.
 */
export function unmappableCharacters(text: string): string[] {
  const { toByte } = loadCodePageTables();
  const missing = new Set<string>();
  for (const char of String(text ?? '')) {
    if (char === '\n' || char === '\r') continue;
    if (!toByte.has(char)) missing.add(char);
  }
  return [...missing];
}

/** Windows-1256 (Arabic) decoder, used by the emulator to read text back. */
export function decodeWindows1256(bytes: Buffer): string {
  const { fromByte } = loadCodePageTables();
  let out = '';
  for (const byte of bytes) {
    out += fromByte[byte] || String.fromCharCode(byte);
  }
  return out;
}

export interface EscPosGeometry {
  paperWidthMm: PaperWidthMm;
  printableWidthMm: number;
  /** Characters per line with font A. */
  columnsFontA: number;
  /** Characters per line with font B. */
  columnsFontB: number;
}

export const ESC_POS_GEOMETRY: Record<PaperWidthMm, EscPosGeometry> = {
  80: { paperWidthMm: 80, printableWidthMm: 72, columnsFontA: 48, columnsFontB: 64 },
  58: { paperWidthMm: 58, printableWidthMm: 48, columnsFontA: 32, columnsFontB: 42 },
};

export function geometryFor(paperWidthMm: PaperWidthMm): EscPosGeometry {
  return ESC_POS_GEOMETRY[paperWidthMm === 58 ? 58 : 80];
}

/** Columns available for the given paper width, font and horizontal scale factor. */
export function columnsFor(paperWidthMm: PaperWidthMm, font: EscPosFont = 'A', scaleX = 1): number {
  const base = font === 'B' ? geometryFor(paperWidthMm).columnsFontB : geometryFor(paperWidthMm).columnsFontA;
  const safeScale = Math.max(1, Math.floor(scaleX));
  return Math.floor(base / safeScale);
}

export interface EscPosBuilderOptions {
  paperWidthMm?: PaperWidthMm;
  /** Character code table number for the Arabic / Windows-1256 table. */
  codePage?: number;
  /** Emit `ESC @` (initialise) at the start of the stream. Default true. */
  initialise?: boolean;
}

/**
 * Fluent ESC/POS byte builder. Every method appends to an internal chunk list and
 * returns `this`, so a receipt reads as one expression.
 */
export class EscPosBuilder {
  private readonly chunks: Buffer[] = [];
  private readonly paperWidthMm: PaperWidthMm;
  private readonly codePage: number;

  constructor(options: EscPosBuilderOptions = {}) {
    this.paperWidthMm = options.paperWidthMm === 58 ? 58 : 80;
    this.codePage = Number.isFinite(options.codePage) ? Number(options.codePage) : CODE_PAGE_WPC1256;
    if (options.initialise !== false) this.initialise();
  }

  get geometry(): EscPosGeometry {
    return geometryFor(this.paperWidthMm);
  }

  private push(...bytes: number[]): this {
    this.chunks.push(Buffer.from(bytes));
    return this;
  }

  private pushBuffer(buffer: Buffer): this {
    this.chunks.push(buffer);
    return this;
  }

  /** `ESC @` — reset printer state (style, alignment, code page). */
  initialise(): this {
    return this.push(ESC, 0x40);
  }

  /** `ESC t n` — select character code table. */
  selectCodePage(page = this.codePage): this {
    return this.push(ESC, 0x74, page & 0xff);
  }

  /** `ESC a n` — justification. */
  align(value: EscPosAlign): this {
    return this.push(ESC, 0x61, ALIGN_CODE[value] ?? 0);
  }

  /** `ESC E n` — emphasised (bold) mode. */
  bold(enabled: boolean): this {
    return this.push(ESC, 0x45, enabled ? 1 : 0);
  }

  /** `ESC - n` — underline mode. */
  underline(thickness: EscPosUnderline = 1): this {
    return this.push(ESC, 0x2d, thickness);
  }

  /** `ESC !` / `GS !` — font and character size multipliers. */
  style(options: { font?: EscPosFont; width?: number; height?: number } = {}): this {
    const font = options.font ?? 'A';
    const scaleX = Math.min(8, Math.max(1, Math.floor(options.width ?? 1)));
    const scaleY = Math.min(8, Math.max(1, Math.floor(options.height ?? 1)));
    if (font === 'B') {
      this.push(ESC, 0x21, 0x01);
    } else {
      this.push(ESC, 0x21, 0x00);
    }
    // GS ! packs both multipliers into one byte: bits 4-6 width, bits 0-2 height (Epson ESC/POS reference).
    return this.push(GS, 0x21, (((scaleX - 1) & 0x07) << 4) | ((scaleY - 1) & 0x07));
  }

  /** `ESC 3 n` — line spacing in dots (0 = printer default). */
  lineSpacing(dots: number): this {
    return this.push(ESC, 0x33, Math.max(0, Math.min(255, Math.floor(dots))));
  }

  /** Raw text in the selected code page. Newlines become `LF`. */
  text(value: string): this {
    const segments = String(value ?? '').split('\n');
    segments.forEach((segment, index) => {
      if (index > 0) this.push(LF);
      if (segment) this.pushBuffer(encodeWindows1256(segment));
    });
    return this;
  }

  /** Text followed by `LF`. */
  line(value = ''): this {
    return this.text(value).feed(1);
  }

  /** `LF` repeated n times. */
  feed(lines = 1): this {
    const count = Math.max(0, Math.min(255, Math.floor(lines)));
    for (let i = 0; i < count; i += 1) this.push(LF);
    return this;
  }

  /** `ESC J n` — feed n dots (1/203 inch) without printing. */
  feedDots(dots: number): this {
    return this.push(ESC, 0x4a, Math.max(0, Math.min(255, Math.floor(dots))));
  }

  /** `ESC d n` — print the buffer and feed n lines. */
  printAndFeed(lines: number): this {
    return this.push(ESC, 0x64, Math.max(0, Math.min(255, Math.floor(lines))));
  }

  /** `ESC p m t1 t2` — cash drawer kick. Pin 2 (m=0) is drawer 1, pin 5 (m=1) is drawer 2. */
  cashDrawerKick(pin: 0 | 1 = 0, onTime = 0x19, offTime = 0xfa): this {
    return this.push(ESC, 0x70, pin === 1 ? 0x01 : 0x00, onTime & 0xff, offTime & 0xff);
  }

  /** `GS V m` — paper cut, after feeding clearance lines. */
  cut(mode: 'full' | 'partial' = 'full', feedBefore = 4): this {
    const m = mode === 'partial' ? 1 : 0;
    return this.feed(feedBefore).push(GS, 0x56, m);
  }

  /** `GS ( k` sequence — store and print a QR code (model 2). */
  qrCode(data: string, options: { moduleSize?: number; errorCorrection?: 'L' | 'M' | 'Q' | 'H' } = {}): this {
    const payload = Buffer.from(String(data ?? ''), 'utf-8');
    const moduleSize = Math.min(16, Math.max(1, Math.floor(options.moduleSize ?? 6)));
    const ec = options.errorCorrection ?? 'M';
    const ecCode = ec === 'L' ? 48 : ec === 'Q' ? 50 : ec === 'H' ? 51 : 49;

    // Model 2: GS ( k 04 00 31 41 32 00
    this.push(GS, 0x28, 0x6b, 0x04, 0x00, 0x31, 0x41, 0x32, 0x00);
    // Module size: GS ( k 03 00 31 43 n
    this.push(GS, 0x28, 0x6b, 0x03, 0x00, 0x31, 0x43, moduleSize);
    // Error correction level: GS ( k 03 00 31 45 n
    this.push(GS, 0x28, 0x6b, 0x03, 0x00, 0x31, 0x45, ecCode);
    // Store data: GS ( k pL pH 31 50 30 <data>
    const length = payload.length + 3;
    this.push(GS, 0x28, 0x6b, length & 0xff, (length >> 8) & 0xff, 0x31, 0x50, 0x30);
    this.pushBuffer(payload);
    // Print stored symbol: GS ( k 03 00 31 51 30
    return this.push(GS, 0x28, 0x6b, 0x03, 0x00, 0x31, 0x51, 0x30);
  }

  /** `GS k` — 1D barcode with human-readable text. */
  barcode(
    symbology: EscPosBarcodeSymbology,
    data: string,
    options: { heightDots?: number; widthDots?: number; hri?: 'none' | 'above' | 'below' | 'both' } = {}
  ): this {
    const value = String(data ?? '');
    const height = Math.min(255, Math.max(1, Math.floor(options.heightDots ?? 80)));
    const width = Math.min(6, Math.max(2, Math.floor(options.widthDots ?? 3)));
    const hri = options.hri ?? 'below';

    // GS H n — human readable text position (0 none, 1 above, 2 below, 3 both)
    this.push(GS, 0x48, hri === 'none' ? 0 : hri === 'above' ? 1 : hri === 'both' ? 3 : 2);
    // GS h n — barcode height, GS w n — module width
    this.push(GS, 0x68, height);
    this.push(GS, 0x77, width);

    if (symbology === 'CODE128') {
      // Code set B, terminated with NUL: GS k 73 <len> {B <data> NUL
      const body = Buffer.from(`{B${value}`, 'latin1');
      this.push(GS, 0x6b, 73, body.length + 1);
      this.pushBuffer(body);
      return this.push(0x00);
    }

    const m = symbology === 'EAN13' ? 67 : 69;
    const body = Buffer.from(value, 'latin1');
    this.push(GS, 0x6b, m, body.length);
    return this.pushBuffer(body);
  }

  /** `GS v 0` — print a 1-bit raster bitmap. */
  rasterImage(widthDots: number, heightDots: number, data: Buffer): this {
    const widthBytes = Math.ceil(widthDots / 8);
    const expected = widthBytes * heightDots;
    if (data.length < expected) {
      throw new Error(`rasterImage needs ${expected} bytes, received ${data.length}`);
    }
    this.push(
      GS,
      0x76,
      0x30,
      0x00,
      widthBytes & 0xff,
      (widthBytes >> 8) & 0xff,
      heightDots & 0xff,
      (heightDots >> 8) & 0xff
    );
    return this.pushBuffer(data.subarray(0, expected));
  }

  /** Two columns padded to the paper width (label left, value right). */
  columns(left: string, right: string, options: { font?: EscPosFont; scaleX?: number } = {}): this {
    const width = columnsFor(this.paperWidthMm, options.font ?? 'A', options.scaleX ?? 1);
    const leftText = String(left ?? '');
    const rightText = String(right ?? '');
    const gap = Math.max(1, width - leftText.length - rightText.length);
    return this.line(`${leftText}${' '.repeat(gap)}${rightText}`);
  }

  /** Horizontal rule across the printable width. */
  rule(char = '-'): this {
    const width = columnsFor(this.paperWidthMm);
    return this.line(String(char || '-').repeat(width));
  }

  build(): Buffer {
    return Buffer.concat(this.chunks);
  }

  get length(): number {
    return this.chunks.reduce((total, chunk) => total + chunk.length, 0);
  }
}
