/**
 * Main-process capture of HID keyboard-wedge scans.
 *
 * The POS search box already accepts a scan when it has focus. This module covers the
 * two cases the renderer cannot: a scan that arrives while focus is elsewhere (the
 * cashier scanned without clicking the field first), and a scan that must be delivered
 * as one event rather than 40 keystrokes spread over whatever input was focused.
 *
 * Capture is opt-in and off by default. While enabled it swallows the keystrokes it
 * buffers (`preventDefault`) and forwards only completed scans, so a capture session
 * can never type into the page underneath it.
 */

import { WedgeKeystroke, WedgeOptions, WedgeScannerBuffer, parseGs1Scan } from './scanner';

export interface ScannerInputEvent {
  preventDefault: () => void;
}

export interface ScannerInput {
  key: string;
  type: string;
  isAutoRepeat?: boolean;
  control?: boolean;
  meta?: boolean;
  alt?: boolean;
}

export interface ScannerCaptureTarget {
  on(event: string, listener: (event: ScannerInputEvent, input: ScannerInput) => void): unknown;
  removeListener(event: string, listener: (event: ScannerInputEvent, input: ScannerInput) => void): unknown;
  send(channel: string, payload: unknown): void;
  isDestroyed?: () => boolean;
}

export interface ScannerScanPayload {
  raw: string;
  durationMs: number;
  keystrokes: number;
  samples: WedgeKeystroke[];
  scan: ReturnType<typeof parseGs1Scan>;
}

export interface ScannerCaptureOptions {
  channel: string;
  buffer?: WedgeScannerBuffer;
  wedge?: Partial<WedgeOptions>;
  /** Injected clock, so tests do not depend on wall time. */
  now?: () => number;
  onScan?: (payload: ScannerScanPayload) => void;
  /** Called for rejected or duplicate bursts, for logging. */
  onRejected?: (raw: string, reason: string) => void;
}

const PRINTABLE_KEY = /^[\x20-\x7e\u0600-\u06ff]$/;

export class ScannerCapture {
  private readonly target: ScannerCaptureTarget;
  private readonly options: ScannerCaptureOptions;
  private readonly buffer: WedgeScannerBuffer;
  private readonly now: () => number;
  private active = false;

  constructor(target: ScannerCaptureTarget, options: ScannerCaptureOptions) {
    this.target = target;
    this.options = options;
    this.buffer = options.buffer ?? new WedgeScannerBuffer(options.wedge);
    this.now = options.now ?? (() => Date.now());
  }

  get enabled(): boolean {
    return this.active;
  }

  enable(): { ok: boolean; error?: string } {
    if (this.active) return { ok: true };
    if (!this.target || (this.target.isDestroyed && this.target.isDestroyed())) {
      return { ok: false, error: 'Window unavailable for scanner capture' };
    }
    this.buffer.reset();
    this.target.on('before-input-event', this.handleInput);
    this.active = true;
    return { ok: true };
  }

  disable(): { ok: boolean } {
    if (!this.active) return { ok: true };
    this.target.removeListener('before-input-event', this.handleInput);
    this.buffer.reset();
    this.active = false;
    return { ok: true };
  }

  private readonly handleInput = (event: ScannerInputEvent, input: ScannerInput): void => {
    if (!this.active) return;
    if (!input || input.type !== 'keyDown') return;
    if (input.isAutoRepeat) return;

    const key = input.key;
    const looksLikePayload = PRINTABLE_KEY.test(key);
    const isEnd = key === 'Enter' || key === 'Tab' || key === 'NumpadEnter';

    // A held modifier means the operator is asking the application for something, not aiming a barcode at it.
    // The payload test is a character-class test, and Ctrl+Plus is the printable "+": swallowing it here ate the
    // View menu's zoom accelerator, so the keyboard could not zoom the till while capture was on (#2671).
    if (input.control || input.meta || input.alt) return;

    if (!looksLikePayload && !isEnd) return;

    // Swallow the burst so it never types into the page while capture is on.
    event.preventDefault();

    const result = this.buffer.feed(key, this.now());
    if (result.type === 'scan') {
      const payload: ScannerScanPayload = {
        raw: result.raw,
        durationMs: result.durationMs,
        keystrokes: result.keystrokes,
        samples: result.samples,
        scan: parseGs1Scan(result.raw),
      };
      this.options.onScan?.(payload);
      this.target.send(this.options.channel, payload);
      return;
    }
    if (result.type === 'rejected') {
      this.options.onRejected?.(result.raw, result.reason);
      return;
    }
    if (result.type === 'duplicate') {
      this.options.onRejected?.(result.raw, 'duplicate');
    }
  };
}
