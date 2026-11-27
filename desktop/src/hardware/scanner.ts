/**
 * USB HID keyboard-wedge scanner handling for GS1 2D codes (DataMatrix / GS1-128).
 *
 * A wedge scanner is a keyboard that types very fast and presses Enter. Three things
 * break at a pharmacy counter, and all three are handled here rather than in the
 * renderer:
 *
 * 1. **Burst detection.** Keystrokes that arrive within a few milliseconds of each
 *    other are one scan; a human types far slower. Buffering by inter-key gap lets the
 *    app treat a scan as a single event instead of 40 separate characters, and lets a
 *    scan that starts in the wrong field still be recovered.
 * 2. **Keyboard layout damage.** With a Windows Arabic layout active, the scanner's
 *    Latin keycodes come out as Arabic letters ("A" becomes "ش"), which silently
 *    corrupts GTIN prefixes and batch numbers. `repairArabicKeyboardLayout` maps the
 *    Windows Arabic (101) keycaps back to the Latin characters the scanner meant.
 * 3. **GS1 structure.** A DataMatrix carries GTIN, expiry, batch and serial packed
 *    with FNC1 separators and an AIM prefix. `parseGs1Scan` normalises those and
 *    returns the fields the POS needs, including the expiry check.
 */

const FNC1 = '\x1d';
const GS1_AIM_PREFIX = /^\](?:d[0-9]|C1|c1|Q3|e0)/i;
const PARENTHESIZED_AI = /\((\d{2,4})\)([^\x1d()]*)/g;

/** GS1 AIs with a fixed data length. */
const FIXED_LENGTH_AIS: Record<string, number> = {
  '00': 18,
  '01': 14,
  '02': 14,
  '11': 6,
  '12': 6,
  '13': 6,
  '15': 6,
  '16': 6,
  '17': 6,
  '20': 2,
};

/** GS1 AIs with a variable data length, terminated by FNC1 (or end of data). */
const VARIABLE_LENGTH_AIS: Record<string, number> = {
  '10': 20,
  '21': 20,
  '22': 20,
  '30': 8,
  '37': 8,
  '240': 30,
  '241': 30,
};

/** Windows Arabic (101) keycap → Latin character. */
const ARABIC_LAYOUT_TO_LATIN: Record<string, string> = {
  'ض': 'q',
  'ص': 'w',
  'ث': 'e',
  'ق': 'r',
  'ف': 't',
  'غ': 'y',
  'ع': 'u',
  'ه': 'i',
  'خ': 'o',
  'ح': 'p',
  'ج': '[',
  'د': ']',
  'ش': 'a',
  'س': 's',
  'ي': 'd',
  'ب': 'f',
  'ل': 'g',
  'ا': 'h',
  'ت': 'j',
  'ن': 'k',
  'م': 'l',
  'ك': ';',
  'ط': "'",
  'ئ': 'z',
  'ء': 'x',
  'ؤ': 'c',
  'ر': 'v',
  'ى': 'n',
  'ة': 'm',
  'و': ',',
  'ز': '.',
  'ظ': '/',
  'ذ': '`',
  'ّ': '~',
  'ﻻ': 'b',
};

/** Arabic-Indic and Persian digits → ASCII digits. */
const ARABIC_DIGITS: Record<string, string> = {
  '٠': '0',
  '١': '1',
  '٢': '2',
  '٣': '3',
  '٤': '4',
  '٥': '5',
  '٦': '6',
  '٧': '7',
  '٨': '8',
  '٩': '9',
  '۰': '0',
  '۱': '1',
  '۲': '2',
  '۳': '3',
  '۴': '4',
  '۵': '5',
  '۶': '6',
  '۷': '7',
  '۸': '8',
  '۹': '9',
};

export function normalizeScanText(raw: string): string {
  let text = String(raw ?? '');
  text = text.replace(/[\u0660-\u0669\u06f0-\u06f9]/g, (digit) => ARABIC_DIGITS[digit] ?? digit);
  // A wedge scanner may emit the AIM symbology identifier as printable characters.
  text = text.replace(GS1_AIM_PREFIX, '');
  // Some scanners translate FNC1 to a literal '<GS>' or '|' when not in raw mode.
  text = text.replace(/<GS>/gi, FNC1).replace(/\r/g, '');
  return text.trim();
}

/**
 * Repair text typed while Windows was in the Arabic keyboard layout. Only applied to
 * payloads that contain Arabic letters, so genuinely Arabic text is never mangled.
 */
export function repairArabicKeyboardLayout(raw: string): string {
  const text = String(raw ?? '');
  if (!/[\u0600-\u06ff]/.test(text)) return text;
  let repaired = '';
  for (const char of text) {
    repaired += ARABIC_LAYOUT_TO_LATIN[char] ?? char;
  }
  return repaired;
}

export interface Gs1Scan {
  raw: string;
  normalized: string;
  isGs1: boolean;
  /** AI (01) GTIN-14. */
  gtin: string;
  /** EAN-13 form of the GTIN when the GTIN starts with 0. */
  ean13: string;
  /** AI (17) expiry as YYYY-MM-DD (day 00 means the last day of the month). */
  expiryDate: string | null;
  batchNumber: string;
  serialNumber: string;
  /** AI (30) or (37) count. */
  count: string;
  isExpired: boolean;
  /** GTIN-14 check digit result, null when there is no GTIN to check. */
  checkDigitValid: boolean | null;
  warnings: string[];
  fields: Record<string, string>;
}

function emptyScan(raw: string, normalized: string): Gs1Scan {
  return {
    raw,
    normalized,
    isGs1: false,
    gtin: '',
    ean13: '',
    expiryDate: null,
    batchNumber: '',
    serialNumber: '',
    count: '',
    isExpired: false,
    checkDigitValid: null,
    warnings: [],
    fields: {},
  };
}

/** GS1 GTIN-14 check digit (modulo 10, weights 3/1 from the right). */
export function gtinCheckDigit(gtin13: string): number | null {
  const digits = String(gtin13 ?? '').replace(/\D/g, '');
  if (digits.length !== 13) return null;
  let sum = 0;
  for (let index = 0; index < 13; index += 1) {
    const digit = Number(digits[digits.length - 1 - index]);
    sum += digit * (index % 2 === 0 ? 3 : 1);
  }
  return (10 - (sum % 10)) % 10;
}

export function isValidGtin(gtin: string): boolean | null {
  const digits = String(gtin ?? '').replace(/\D/g, '');
  if (digits.length !== 14) return null;
  const expected = gtinCheckDigit(digits.slice(0, 13));
  if (expected === null) return null;
  return expected === Number(digits[13]);
}

function parseGs1Date(yymmdd: string): string | null {
  if (!/^\d{6}$/.test(yymmdd)) return null;
  const year = 2000 + Number(yymmdd.slice(0, 2));
  const month = Number(yymmdd.slice(2, 4));
  let day = Number(yymmdd.slice(4, 6));
  if (month < 1 || month > 12) return null;
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  if (day === 0) {
    day = lastDay;
  } else if (day < 1 || day > lastDay) {
    return null;
  }
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function parseParenthesizedFields(body: string): Record<string, string> {
  const fields: Record<string, string> = {};
  PARENTHESIZED_AI.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = PARENTHESIZED_AI.exec(body)) !== null) {
    const ai = match[1];
    const value = match[2].trim().replace(/\x1d+$/, '');
    if (!(ai in fields)) fields[ai] = value;
  }
  return fields;
}

function parseRawFields(body: string): Record<string, string> {
  const fields: Record<string, string> = {};
  let index = 0;

  while (index < body.length) {
    while (index < body.length && body[index] === FNC1) index += 1;
    if (index >= body.length) break;

    const ai2 = body.slice(index, index + 2);
    const ai3 = body.slice(index, index + 3);

    if (ai2 in FIXED_LENGTH_AIS) {
      const length = FIXED_LENGTH_AIS[ai2];
      index += 2;
      const value = body.slice(index, index + length);
      index += value.length;
      if (!(ai2 in fields)) fields[ai2] = value.replace(/\x1d+$/, '');
      continue;
    }

    if (ai2 in VARIABLE_LENGTH_AIS) {
      index += 2;
      const terminator = body.indexOf(FNC1, index);
      const end = terminator === -1 ? body.length : terminator;
      const value = body.slice(index, end).slice(0, VARIABLE_LENGTH_AIS[ai2]);
      index = terminator === -1 ? body.length : terminator + 1;
      if (!(ai2 in fields)) fields[ai2] = value;
      continue;
    }

    if (ai3 in VARIABLE_LENGTH_AIS) {
      index += 3;
      const terminator = body.indexOf(FNC1, index);
      const end = terminator === -1 ? body.length : terminator;
      const value = body.slice(index, end).slice(0, VARIABLE_LENGTH_AIS[ai3]);
      index = terminator === -1 ? body.length : terminator + 1;
      if (!(ai3 in fields)) fields[ai3] = value;
      continue;
    }

    // Unknown AI: skip to the next separator rather than guessing a length.
    const terminator = body.indexOf(FNC1, index);
    if (terminator === -1) break;
    index = terminator + 1;
  }

  return fields;
}

export interface Gs1ParseOptions {
  /** Today as YYYY-MM-DD, for deterministic expiry checks. Defaults to the local date. */
  today?: string;
}

function localToday(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

/**
 * Parse a scanned payload into GS1 fields. Handles raw DataMatrix streams with FNC1
 * separators, the AIM symbology prefix, parenthesised human-readable form
 * `(01)06221034030019(17)270331(10)BATCH`, and plain 1D EAN-13 barcodes.
 */
export function parseGs1Scan(raw: string, options: Gs1ParseOptions = {}): Gs1Scan {
  const original = String(raw ?? '');
  let normalized = normalizeScanText(original);
  const warnings: string[] = [];

  if (/[\u0600-\u06ff]/.test(normalized)) {
    normalized = repairArabicKeyboardLayout(normalized);
    warnings.push('Payload contained Arabic-layout characters; repaired to Latin keycaps.');
  }

  if (!normalized) {
    const scan = emptyScan(original, normalized);
    scan.warnings.push('Empty scan payload.');
    return scan;
  }

  const hasParentheses = /\(\d{2,4}\)/.test(normalized);
  let fields: Record<string, string> = {};
  let isGs1 = false;

  if (hasParentheses) {
    fields = parseParenthesizedFields(normalized);
    isGs1 = ['01', '17', '10', '21'].some((ai) => ai in fields);
  } else if (normalized.includes(FNC1) || /^01\d{14}/.test(normalized)) {
    fields = parseRawFields(normalized);
    isGs1 = ['01', '17', '10', '21'].some((ai) => ai in fields);
  }

  if (!isGs1) {
    const scan = emptyScan(original, normalized);
    scan.ean13 = /^\d{13}$/.test(normalized) ? normalized : '';
    if (!scan.ean13) scan.warnings.push('Not a GS1 payload and not a 13-digit EAN barcode.');
    return scan;
  }

  const gtinRaw = (fields['01'] ?? '').replace(/\s+/g, '').slice(0, 14);
  const gtin = /^\d{14}$/.test(gtinRaw) ? gtinRaw : '';
  const ean13 = gtin.length === 14 && gtin.startsWith('0') ? gtin.slice(1) : '';
  const expiryDate = parseGs1Date((fields['17'] ?? '').slice(0, 6));
  const today = options.today ?? localToday();

  if (!gtin) warnings.push('GS1 payload has no valid 14-digit GTIN (AI 01).');
  if (fields['17'] && !expiryDate) warnings.push(`AI 17 expiry "${fields['17']}" is not a valid YYMMDD date.`);

  const checkDigitValid = gtin ? isValidGtin(gtin) : null;
  if (checkDigitValid === false) warnings.push('GTIN check digit does not match; the pack label may be damaged.');

  return {
    raw: original,
    normalized,
    isGs1: true,
    gtin,
    ean13,
    expiryDate,
    batchNumber: (fields['10'] ?? '').slice(0, 20).trim(),
    serialNumber: (fields['21'] ?? '').slice(0, 20).trim(),
    count: (fields['30'] ?? fields['37'] ?? '').slice(0, 8).trim(),
    isExpired: expiryDate !== null && expiryDate <= today,
    checkDigitValid,
    warnings,
    fields,
  };
}

export interface WedgeOptions {
  /** Longest gap between keystrokes that still belongs to one scan. */
  maxKeystrokeGapMs: number;
  /** Shortest burst accepted as a scan. */
  minLength: number;
  /** Longest accepted burst duration. */
  maxBurstDurationMs: number;
  /** Keys that end a scan without being part of the payload. */
  terminators: string[];
  /** Repeat payloads inside this window are treated as duplicates. */
  duplicateWindowMs: number;
}

export const DEFAULT_WEDGE_OPTIONS: WedgeOptions = {
  maxKeystrokeGapMs: 60,
  minLength: 4,
  maxBurstDurationMs: 2000,
  terminators: ['Enter', 'Tab', 'NumpadEnter'],
  duplicateWindowMs: 1500,
};

export type WedgeResult =
  | { type: 'buffered'; length: number }
  | { type: 'scan'; raw: string; durationMs: number; keystrokes: number; samples: WedgeKeystroke[] }
  | { type: 'duplicate'; raw: string }
  | { type: 'rejected'; raw: string; reason: 'too-short' | 'too-slow' };

/**
 * Buffers keystrokes into scans. Feed every key event with its timestamp; a completed
 * scan comes back as one `scan` result.
 */
export class WedgeScannerBuffer {
  private readonly options: WedgeOptions;
  private keys: string[] = [];
  private times: number[] = [];
  private startedAt = 0;
  private lastAt = 0;
  private lastScan: { raw: string; at: number } | null = null;

  constructor(options: Partial<WedgeOptions> = {}) {
    this.options = { ...DEFAULT_WEDGE_OPTIONS, ...options };
  }

  get pending(): string {
    return this.keys.join('');
  }

  reset(): void {
    this.keys = [];
    this.times = [];
    this.startedAt = 0;
    this.lastAt = 0;
  }

  feed(key: string, at: number): WedgeResult {
    const timestamp = Number.isFinite(at) ? at : Date.now();
    const isTerminator = this.options.terminators.includes(key);

    if (isTerminator) {
      return this.complete(timestamp);
    }

    if (this.keys.length > 0 && timestamp - this.lastAt > this.options.maxKeystrokeGapMs) {
      // A long pause splits bursts: the previous fragment was typed by a human.
      this.reset();
    }

    if (this.keys.length === 0) {
      this.startedAt = timestamp;
    }
    this.keys.push(key);
    this.times.push(timestamp);
    this.lastAt = timestamp;
    return { type: 'buffered', length: this.keys.length };
  }

  private complete(timestamp: number): WedgeResult {
    const raw = this.keys.join('');
    const durationMs = this.keys.length > 0 ? timestamp - this.startedAt : 0;
    const keystrokes = this.keys.length;
    const samples: WedgeKeystroke[] = this.keys.map((key, index) => ({ key, at: this.times[index] }));
    this.reset();

    if (keystrokes === 0) {
      return { type: 'rejected', raw: '', reason: 'too-short' };
    }
    if (keystrokes < this.options.minLength) {
      return { type: 'rejected', raw, reason: 'too-short' };
    }
    if (durationMs > this.options.maxBurstDurationMs) {
      return { type: 'rejected', raw, reason: 'too-slow' };
    }

    if (this.lastScan && this.lastScan.raw === raw && timestamp - this.lastScan.at <= this.options.duplicateWindowMs) {
      this.lastScan = { raw, at: timestamp };
      return { type: 'duplicate', raw };
    }

    this.lastScan = { raw, at: timestamp };
    return { type: 'scan', raw, durationMs, keystrokes, samples };
  }
}

export interface WedgeKeystroke {
  key: string;
  /** Milliseconds since the epoch. */
  at: number;
}

export interface WedgeDiagnostics {
  keystrokes: number;
  durationMs: number;
  averageGapMs: number;
  maxGapMs: number;
  charsPerSecond: number;
  /** True when the timing is machine-like (well under human typing speed). */
  looksLikeScanner: boolean;
  verdict: string;
  raw: string;
  scan: Gs1Scan;
}

/**
 * Turn a captured keystroke trace into an operator-readable verdict. This is what the
 * scanner panel in Desktop Settings shows, and what the pilot checklist records.
 */
export function diagnoseWedge(samples: WedgeKeystroke[], options: Gs1ParseOptions = {}): WedgeDiagnostics {
  const trace = (samples ?? []).filter((sample) => typeof sample?.key === 'string');
  const times = trace.map((sample) => Number(sample.at)).filter((at) => Number.isFinite(at));
  const raw = trace.map((sample) => sample.key).join('');

  const gaps: number[] = [];
  for (let index = 1; index < times.length; index += 1) {
    gaps.push(Math.max(0, times[index] - times[index - 1]));
  }

  const durationMs = times.length > 1 ? Math.max(0, times[times.length - 1] - times[0]) : 0;
  const averageGapMs = gaps.length > 0 ? gaps.reduce((total, gap) => total + gap, 0) / gaps.length : 0;
  const maxGapMs = gaps.length > 0 ? Math.max(...gaps) : 0;
  const charsPerSecond = durationMs > 0 ? Math.round(((trace.length - 1) / durationMs) * 1000) : 0;
  const looksLikeScanner = trace.length >= 6 && durationMs > 0 && averageGapMs <= 30;

  const scan = parseGs1Scan(raw, options);

  let verdict: string;
  if (trace.length === 0) {
    verdict = 'No keystrokes captured. Scan a pack while capture is running.';
  } else if (looksLikeScanner && scan.isGs1) {
    verdict = `Scanner detected: ${trace.length} keystrokes at ~${charsPerSecond} chars/s, GS1 payload parsed.`;
  } else if (looksLikeScanner) {
    verdict = `Scanner detected: ${trace.length} keystrokes at ~${charsPerSecond} chars/s, but the payload is not GS1. Check the scanner's GS1 / AIM prefix mode.`;
  } else if (scan.isGs1) {
    verdict = `GS1 payload parsed, but the typing speed looks human (${charsPerSecond} chars/s). Capture may have included manual keys.`;
  } else {
    verdict = `No scanner burst detected (${charsPerSecond} chars/s over ${durationMs}ms) and no GS1 payload found.`;
  }

  return {
    keystrokes: trace.length,
    durationMs,
    averageGapMs: Math.round(averageGapMs * 10) / 10,
    maxGapMs,
    charsPerSecond,
    looksLikeScanner,
    verdict,
    raw,
    scan,
  };
}
