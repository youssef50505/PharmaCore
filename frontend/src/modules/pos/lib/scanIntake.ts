/**
 * What the till does with a barcode, wherever the barcode arrives.
 *
 * A wedge scanner is a keyboard: its characters land in whatever has focus. That means a pack scanned while the
 * cashier is on a quantity cell types 13 digits into the quantity and presses Enter, which the grid reads as "next
 * cell" - a wrong quantity that nobody sees and a sale that completes on it. The scan has to be recognised before the
 * field keeps it, and resolved by the same rule the search box uses, or the two paths drift apart.
 *
 * Two pieces live here, both pure so they can be asserted without a browser:
 *  - `ScanBurst` recognises a scanner burst from key timing. It cannot stop the first character (nothing can: the key
 *    is already in the field when the renderer hears it), so it stops every character after it and reports the whole
 *    payload, and the caller puts the field back the way it was.
 *  - `resolveScan` answers what a payload is: an expired pack, one medicine, or nothing registered. It matches the
 *    barcode exactly and never falls back to a name search - a dropped digit must not add the wrong medicine.
 */

import type { MedicineItem } from '@/shared/types';
import { parseGs1Barcode } from '@/shared/lib/gs1Parser';
import { normalizeSearch } from '@/shared/lib/searchText';
import { sameBarcode, unwrapInternalQr } from '@/shared/lib/barcodeCheck';

export type ScanResolution =
  | { kind: 'expired'; expiryDate: string }
  | { kind: 'match'; medicine: MedicineItem }
  | { kind: 'none' };

/**
 * The medicine a scanned payload names, the expiry that forbids the sale, or nothing.
 *
 * The rules are the ones the search box has always used on Enter (`POSPage.handleSearchKey`), moved here so a scan
 * that arrives through the desktop bridge or through a quantity cell resolves identically: exact barcode, the
 * normalised form, the same-barcode form, and the GTIN/EAN-13 the GS1 parser recovered.
 */
export function resolveScan(raw: string, medicines: MedicineItem[]): ScanResolution {
  const scanned = unwrapInternalQr(String(raw ?? ''));
  if (scanned.trim() === '') return { kind: 'none' };

  const gs1 = parseGs1Barcode(scanned);
  if (gs1.isGs1 && gs1.isExpired) return { kind: 'expired', expiryDate: gs1.expiryDate || '' };

  const qNorm = normalizeSearch(scanned);
  const exact = medicines.find(
    (m) =>
      m.barcode === scanned.trim() ||
      normalizeSearch(m.barcode) === qNorm ||
      sameBarcode(m.barcode, qNorm) ||
      (gs1.isGs1 && (m.barcode === gs1.ean13 || m.barcode === gs1.gtin))
  );
  return exact ? { kind: 'match', medicine: exact } : { kind: 'none' };
}

export interface ScanBurstOptions {
  /** Longest gap between two keystrokes that still belongs to one burst. A human types slower than this. */
  maxGapMs?: number;
  /** Shortest payload treated as a barcode rather than as fast typing. EAN-8 is the shortest barcode in the wild. */
  minBarcodeLength?: number;
  /** Longest accepted burst, so a stuck key is not read as a scan. */
  maxBurstMs?: number;
}

export type BurstFeed =
  | { type: 'pass' }
  | { type: 'swallow' }
  | { type: 'complete'; raw: string; isBarcode: boolean };

const DEFAULT_MAX_GAP_MS = 60;
const DEFAULT_MIN_BARCODE_LENGTH = 6;
const DEFAULT_MAX_BURST_MS = 2000;

const TERMINATORS = ['Enter', 'NumpadEnter', 'Tab'];

const isPrintable = (key: string): boolean => key.length === 1;

/**
 * Recognises a scanner burst in a field that also takes typing.
 *
 * The first character is never swallowed - it is already in the field by the time this sees the key - so a burst is
 * only confirmed on the second key, which arrives within `maxGapMs` of the first. From then on every key is stopped
 * and buffered, and the terminator (Enter) returns the whole payload. `isBarcode` is false for a short burst, and the
 * caller then treats it as typing: the digits go back into the field they were headed for.
 */
export class ScanBurst {
  private readonly maxGapMs: number;
  private readonly minBarcodeLength: number;
  private readonly maxBurstMs: number;
  private last: { key: string; at: number } | null = null;
  private keys: string[] = [];
  private startedAt = 0;
  private active = false;

  constructor(options: ScanBurstOptions = {}) {
    this.maxGapMs = options.maxGapMs ?? DEFAULT_MAX_GAP_MS;
    this.minBarcodeLength = options.minBarcodeLength ?? DEFAULT_MIN_BARCODE_LENGTH;
    this.maxBurstMs = options.maxBurstMs ?? DEFAULT_MAX_BURST_MS;
  }

  get pending(): boolean {
    return this.active;
  }

  reset(): void {
    this.last = null;
    this.keys = [];
    this.startedAt = 0;
    this.active = false;
  }

  /**
   * `modifiers` is what the key event carried. A held Control/Alt/Meta means the operator is asking the application
   * for something (Ctrl+A selects the cell before typing over it), never aiming a barcode at it - the same rule the
   * desktop capture learned the hard way (#2671). Counting the `a` of Ctrl+A as a first character made the next
   * digit a burst, and the digit was swallowed: the cashier's quantity never arrived.
   */
  feed(key: string, at: number, modifiers: { control?: boolean; meta?: boolean; alt?: boolean } = {}): BurstFeed {
    const timestamp = Number.isFinite(at) ? at : 0;
    if (modifiers.control || modifiers.meta || modifiers.alt) {
      this.reset();
      return { type: 'pass' };
    }
    const terminator = TERMINATORS.includes(key);

    if (this.active) {
      if (terminator) return this.complete(timestamp);
      if (timestamp - (this.last?.at ?? timestamp) > this.maxGapMs) {
        // the burst stopped mid-way: everything swallowed so far - this key included - was typing after all, and
        // goes back into the field as text
        this.keys.push(key);
        this.last = { key, at: timestamp };
        return this.complete(timestamp, false);
      }
      this.keys.push(key);
      this.last = { key, at: timestamp };
      return { type: 'swallow' };
    }

    if (terminator || !isPrintable(key)) {
      this.last = null;
      return { type: 'pass' };
    }

    const previous = this.last;
    if (previous && timestamp - previous.at <= this.maxGapMs) {
      // second key within the scanner's cadence: this is a burst, and the first key is its first character
      this.active = true;
      this.startedAt = previous.at;
      this.keys = [previous.key, key];
      this.last = { key, at: timestamp };
      return { type: 'swallow' };
    }

    this.last = { key, at: timestamp };
    return { type: 'pass' };
  }

  private complete(timestamp: number, allowBarcode = true): BurstFeed {
    const raw = this.keys.join('');
    const durationMs = timestamp - this.startedAt;
    const isBarcode =
      allowBarcode && raw.length >= this.minBarcodeLength && durationMs <= this.maxBurstMs;
    this.reset();
    return { type: 'complete', raw, isBarcode };
  }
}
