import { describe, expect, it } from 'vitest';
import { ScannerCapture, ScannerCaptureTarget } from '../src/hardware/scannerCapture';

const GTIN = '06221034030014';
const PAYLOAD = `01${GTIN}17${'270331'}10B1`;
const CHANNEL = 'pharmacore:scanner-scan';

class FakeTarget implements ScannerCaptureTarget {
  public readonly listeners = new Map<string, (event: { preventDefault: () => void }, input: { key: string; type: string; isAutoRepeat?: boolean }) => void>();
  public readonly sent: Array<{ channel: string; payload: unknown }> = [];
  public destroyed = false;

  on(event: string, listener: (event: { preventDefault: () => void }, input: { key: string; type: string }) => void): unknown {
    this.listeners.set(event, listener);
    return this;
  }

  removeListener(event: string): unknown {
    this.listeners.delete(event);
    return this;
  }

  send(channel: string, payload: unknown): void {
    this.sent.push({ channel, payload });
  }

  isDestroyed(): boolean {
    return this.destroyed;
  }

  press(key: string, type = 'keyDown', mods: { control?: boolean; meta?: boolean; alt?: boolean } = {}): boolean {
    let prevented = false;
    const listener = this.listeners.get('before-input-event');
    listener?.({ preventDefault: () => { prevented = true; } }, { key, type, ...mods });
    return prevented;
  }
}

function makeCapture(target: FakeTarget, gapMs = 6) {
  let clock = 1000;
  const capture = new ScannerCapture(target, {
    channel: CHANNEL,
    now: () => {
      const current = clock;
      clock += gapMs;
      return current;
    },
  });
  return capture;
}

describe('Main-process HID scanner capture', () => {
  it('swallows a fast burst and forwards exactly one parsed scan', () => {
    const target = new FakeTarget();
    const capture = makeCapture(target);

    expect(capture.enable()).toEqual({ ok: true });
    expect(capture.enabled).toBe(true);

    const prevented: boolean[] = [];
    for (const key of PAYLOAD) prevented.push(target.press(key));
    prevented.push(target.press('Enter'));

    expect(prevented.every(Boolean)).toBe(true);
    expect(target.sent).toHaveLength(1);
    expect(target.sent[0].channel).toBe(CHANNEL);

    const payload = target.sent[0].payload as { raw: string; keystrokes: number; scan: { isGs1: boolean; gtin: string; batchNumber: string } };
    expect(payload.raw).toBe(PAYLOAD);
    expect(payload.keystrokes).toBe(PAYLOAD.length);
    expect(payload.scan.isGs1).toBe(true);
    expect(payload.scan.gtin).toBe(GTIN);
    expect(payload.scan.batchNumber).toBe('B1');
  });

  it('ignores keys it does not own and stops forwarding once disabled', () => {
    const target = new FakeTarget();
    const capture = makeCapture(target);
    capture.enable();

    expect(target.press('Shift')).toBe(false);
    expect(target.press('a', 'keyUp')).toBe(false);

    capture.disable();
    expect(capture.enabled).toBe(false);
    expect(target.listeners.size).toBe(0);
    expect(target.press('5')).toBe(false);
    expect(target.sent).toHaveLength(0);
  });

  it('drops a duplicate scan and reports the reason instead of double-adding a pack', () => {
    const target = new FakeTarget();
    const rejected: Array<[string, string]> = [];
    let clock = 1000;
    const capture = new ScannerCapture(target, {
      channel: CHANNEL,
      now: () => {
        const current = clock;
        clock += 5;
        return current;
      },
      onRejected: (raw, reason) => rejected.push([raw, reason]),
    });

    capture.enable();
    for (const key of PAYLOAD) target.press(key);
    target.press('Enter');
    for (const key of PAYLOAD) target.press(key);
    target.press('Enter');

    expect(target.sent).toHaveLength(1);
    expect(rejected).toEqual([[PAYLOAD, 'duplicate']]);
  });

  it('refuses to enable without a live window', () => {
    const target = new FakeTarget();
    target.destroyed = true;
    const capture = makeCapture(target);

    expect(capture.enable()).toEqual({ ok: false, error: 'Window unavailable for scanner capture' });
    expect(capture.enabled).toBe(false);
  });

  // The payload test is a character-class test, and Ctrl+Plus is the printable "+". Before this guard the
  // handler swallowed the View menu's zoom accelerator, so a till with capture on could not be zoomed from the
  // keyboard at all (#2671). A held modifier means the operator is asking the application for something.
  it('never swallows a keystroke that is holding a modifier', () => {
    const target = new FakeTarget();
    const capture = makeCapture(target);
    capture.enable();

    expect(target.press('+', 'keyDown', { control: true, shift: true })).toBe(false);
    expect(target.press('-', 'keyDown', { control: true })).toBe(false);
    expect(target.press('0', 'keyDown', { control: true })).toBe(false);
    expect(target.press('p', 'keyDown', { meta: true })).toBe(false);
    expect(target.press('Enter', 'keyDown', { alt: true })).toBe(false);
    // nothing was buffered or forwarded by those
    expect(target.sent).toHaveLength(0);

    // and a plain scan still behaves exactly as before
    for (const key of PAYLOAD) expect(target.press(key)).toBe(true);
    expect(target.press('Enter')).toBe(true);
    expect(target.sent).toHaveLength(1);
  });
});
