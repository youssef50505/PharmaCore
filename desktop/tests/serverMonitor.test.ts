import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ProbeResult } from '../src/server/discovery';
import { ServerMonitor, type ServerSnapshot } from '../src/server/serverMonitor';

const OK: ProbeResult = { status: 200, latencyMs: 4, body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v1.0.1' }) };
const DB_DOWN: ProbeResult = { status: 503, latencyMs: 6, body: JSON.stringify({ status: 'degraded', database: 'unreachable', system: 'PharmaCore v1.0.1' }) };
const NOBODY: ProbeResult = { status: 0, latencyMs: 2500, body: '', error: 'connect ECONNREFUSED' };
const ROUTER: ProbeResult = { status: 200, latencyMs: 3, body: '<html>router</html>' };

function make(results: ProbeResult[], opts: Partial<ConstructorParameters<typeof ServerMonitor>[0]> = {}) {
  const calls: number[] = [];
  let i = 0;
  const monitor = new ServerMonitor({
    getTarget: () => 'http://192.168.1.100:8000',
    probe: async () => {
      calls.push(Date.now());
      return results[Math.min(i++, results.length - 1)];
    },
    ...opts,
  });
  const changes: ServerSnapshot[] = [];
  monitor.on('change', (s: ServerSnapshot) => changes.push(s));
  return { monitor, changes, calls };
}

describe('ServerMonitor', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('goes online on the first good answer', async () => {
    const { monitor, changes } = make([OK]);
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('online');
    expect(snap.latencyMs).toBe(4);
    expect(snap.lastOkAt).not.toBeNull();
    expect(changes.map((c) => c.state)).toEqual(['online']);
  });

  it('one lost check does not flip an online server, two do (hysteresis)', async () => {
    const { monitor, changes } = make([OK, NOBODY, NOBODY, OK]);
    await monitor.checkNow();
    expect((await monitor.checkNow()).state).toBe('online');
    expect((await monitor.checkNow()).state).toBe('offline');
    expect((await monitor.checkNow()).state).toBe('online');
    expect(changes.map((c) => c.state)).toEqual(['online', 'offline', 'online']);
  });

  it('a server without a database is degraded, not offline', async () => {
    const { monitor } = make([OK, DB_DOWN, DB_DOWN, DB_DOWN]);
    await monitor.checkNow();
    for (let i = 0; i < 3; i++) expect((await monitor.checkNow()).state).toBe('degraded');
  });

  // The cashier's screen has one place to read the sentence from, and it is this snapshot. Until it carried one for
  // these two states, the page had nothing to show: a terminal with internet and a dead server said nothing at all,
  // and the cashier learned at the end of the cart, with the customer waiting.
  it('carries the cashier sentence when the server is offline, and clears it when it is back', async () => {
    const { monitor } = make([NOBODY, NOBODY, OK]);
    await monitor.checkNow();
    const down = await monitor.checkNow();
    expect(down.state).toBe('offline');
    expect(down.noteAr).toContain('السيرفر مش متاح');
    expect(down.noteEn).toContain('unreachable');
    // it says the two things a cashier must act on: nothing can be recorded, and the cart is not lost
    expect(down.noteAr).toContain('مفيش بيع ولا مرتجع');
    expect(down.noteAr).toContain('محفوظة');

    const back = await monitor.checkNow();
    expect(back.state).toBe('online');
    expect(back.noteAr).toBe('');
    expect(back.noteEn).toBe('');
  });

  it('carries the cashier sentence when the database is the part that is down', async () => {
    const { monitor } = make([OK, DB_DOWN, DB_DOWN]);
    await monitor.checkNow();
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('degraded');
    expect(snap.noteAr).toContain('قاعدة بياناته');
    expect(snap.noteAr).toContain('مفيش بيع');
  });

  it('something that is not PharmaCore on that address counts as offline', async () => {
    const { monitor } = make([ROUTER, ROUTER]);
    await monitor.checkNow();
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('offline');
    expect(snap.detail).toContain('not a PharmaCore server');
  });

  it('checks every intervalMs while online and backs off while offline', async () => {
    const { monitor, calls } = make([OK, NOBODY], { intervalMs: 5000, maxBackoffMs: 8000, offlineAfter: 1 });
    monitor.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toHaveLength(1); // online
    await vi.advanceTimersByTimeAsync(5000);
    expect(calls).toHaveLength(2); // first miss -> offline
    // offline: waits 1s, 2s, 4s, then caps at 8s
    const stamps: number[] = [];
    for (let n = 0; n < 5; n++) {
      const before = calls.length;
      let waited = 0;
      while (calls.length === before && waited < 20000) {
        await vi.advanceTimersByTimeAsync(500);
        waited += 500;
      }
      stamps.push(waited);
    }
    expect(stamps).toEqual([1000, 2000, 4000, 8000, 8000]);
    monitor.stop();
  });

  it('recovers within one back-off step after the server returns', async () => {
    const { monitor } = make([NOBODY, NOBODY, OK], { offlineAfter: 2 });
    monitor.start();
    await vi.advanceTimersByTimeAsync(0);
    await vi.advanceTimersByTimeAsync(1000);
    expect(monitor.snapshot().state).toBe('offline');
    await vi.advanceTimersByTimeAsync(2000);
    expect(monitor.snapshot().state).toBe('online');
    monitor.stop();
  });

  it('live traffic failures count and trigger an immediate re-check', async () => {
    const { monitor, calls } = make([OK, OK], { offlineAfter: 2 });
    monitor.start();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toHaveLength(1);
    monitor.reportFailure('ECONNRESET');
    await vi.advanceTimersByTimeAsync(0);
    expect(calls).toHaveLength(2);
    expect(monitor.snapshot().state).toBe('online'); // the re-check answered, failures reset
    monitor.stop();
  });

  it('two live failures flip to offline without waiting for the timer', async () => {
    const { monitor } = make([OK], { offlineAfter: 2 });
    monitor.start();
    await vi.advanceTimersByTimeAsync(0);
    monitor.reportFailure('ECONNRESET');
    monitor.reportFailure('ECONNRESET');
    expect(monitor.snapshot().state).toBe('offline');
    monitor.stop();
  });

  it('a stopped monitor ignores live failures and forgets any offline verdict', async () => {
    const { monitor } = make([OK], { offlineAfter: 2 });
    monitor.start();
    await vi.advanceTimersByTimeAsync(0);
    monitor.reportFailure('ECONNRESET');
    monitor.reportFailure('ECONNRESET');
    expect(monitor.snapshot().state).toBe('offline');
    // Engine switched to local mode: the watch stops and must clear its verdict,
    // or the loopback proxy 503s every API call forever (soak-found bug).
    monitor.stop();
    expect(monitor.snapshot().state).toBe('unknown');
    expect(monitor.snapshot().consecutiveFailures).toBe(0);
    monitor.reportFailure('socket hang up');
    monitor.reportFailure('socket hang up');
    expect(monitor.snapshot().state).toBe('unknown');
  });

  it('a never-started monitor ignores live failures (local-engine mode)', () => {
    const { monitor } = make([OK], { offlineAfter: 2 });
    monitor.reportFailure('socket hang up');
    monitor.reportFailure('socket hang up');
    expect(monitor.snapshot().state).toBe('unknown');
    expect(monitor.snapshot().consecutiveFailures).toBe(0);
  });

  it('joins overlapping checks and stops cleanly', async () => {
    const { monitor, calls } = make([OK]);
    const [a, b] = await Promise.all([monitor.checkNow(), monitor.checkNow()]);
    expect(a.state).toBe(b.state);
    expect(calls).toHaveLength(1);
    monitor.start();
    monitor.stop();
    await vi.advanceTimersByTimeAsync(60000);
    expect(calls.length).toBeLessThanOrEqual(2);
  });

  it('a throwing probe is a failure, not a crash', async () => {
    const monitor = new ServerMonitor({ getTarget: () => 'http://x:1', probe: async () => { throw new Error('boom'); }, offlineAfter: 1 });
    expect((await monitor.checkNow()).state).toBe('offline');
  });
});

const OK_SAME = { status: 200, latencyMs: 4, body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v2.0.10', version: '2.0.10' }) } as ProbeResult;
const OK_OTHER = { status: 200, latencyMs: 4, body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v2.0.11', version: '2.0.11' }) } as ProbeResult;
const OK_OTHER_MAJOR = { status: 200, latencyMs: 4, body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v2.1.0', version: '2.1.0' }) } as ProbeResult;
const OK_NO_VERSION = { status: 200, latencyMs: 4, body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v2.0.10' }) } as ProbeResult;
const OK_RC = { status: 200, latencyMs: 4, body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v2.0.11', version: '2.0.11' }) } as ProbeResult;

describe('ServerMonitor version gate', () => {
  it('another major.minor is version_mismatch, never online', async () => {
    const { monitor } = make([OK_OTHER_MAJOR], { clientVersion: '2.0.10' });
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('version_mismatch');
    expect(snap.versionVerdict).toBe('mismatch');
    expect(snap.serverVersion).toBe('2.1.0');
    expect(snap.clientVersion).toBe('2.0.10');
    expect(snap.detail).toContain('2.1.0');
    expect(snap.detail).toContain('2.0.10');
  });

  it('a patch difference keeps selling and puts the pair of numbers on the counter', async () => {
    const { monitor } = make([OK_OTHER], { clientVersion: '2.0.10' });
    const snap = await monitor.checkNow();
    // not a refusal: the state is its own, so a screen can draw a line instead of a block
    expect(snap.state).toBe('version_note');
    expect(snap.versionVerdict).toBe('patch');
    expect(snap.detail).toContain('allowed');
    // and the sentence the cashier reads names both sides, so one support call is enough
    expect(snap.noteAr).toContain('2.0.11');
    expect(snap.noteAr).toContain('2.0.10');
    expect(snap.noteAr).toContain('البيع شغال');
    expect(snap.noteEn).toContain('Selling is allowed');
  });

  it('a server that declares no version keeps selling, and the counter says it declared nothing', async () => {
    const { monitor } = make([OK_NO_VERSION], { clientVersion: '2.0.10' });
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('version_note');
    expect(snap.versionVerdict).toBe('unknown');
    expect(snap.serverVersion).toBeNull();
    expect(snap.detail).toContain('no version');
    expect(snap.noteAr).toContain('مش معلن إصداره');
    expect(snap.noteAr).toContain('2.0.10');
  });

  it('an -rc build of the same major.minor keeps selling, and says the patch differs', async () => {
    const { monitor } = make([OK_RC], { clientVersion: '2.0.11-rc2' });
    expect((await monitor.checkNow()).state).toBe('version_note');
  });

  it('the same version is online and says nothing at all', async () => {
    const { monitor } = make([OK_SAME], { clientVersion: '2.0.10' });
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('online');
    expect(snap.versionVerdict).toBe('ok');
    expect(snap.noteAr).toBe('');
    expect(snap.noteEn).toBe('');
  });

  it('a version note re-checks on the normal interval, never on the failure backoff', async () => {
    // the note is a live server on another release, not a lost packet: treating it as a failure would re-check it
    // once a second and hammer the counter's own server
    vi.useFakeTimers();
    try {
      const { monitor, calls } = make([OK_OTHER], { clientVersion: '2.0.10', intervalMs: 5000 });
      monitor.start();
      await vi.advanceTimersByTimeAsync(10);
      const before = calls.length;
      expect(before).toBeGreaterThan(0);
      await vi.advanceTimersByTimeAsync(1500);
      expect(calls.length).toBe(before);
      await vi.advanceTimersByTimeAsync(6000);
      expect(calls.length).toBeGreaterThan(before);
    } finally {
      vi.useRealTimers();
    }
  });

  it('a mismatch is a steady answer: it never turns into offline by counting failures', async () => {
    const { monitor } = make([OK_OTHER_MAJOR], { clientVersion: '2.0.10', offlineAfter: 1 });
    await monitor.checkNow();
    await monitor.checkNow();
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('version_mismatch');
    expect(snap.consecutiveFailures).toBe(0);
  });

  it('the same version stays online and reports both numbers', async () => {
    const { monitor } = make([OK_SAME], { clientVersion: '2.0.10' });
    const snap = await monitor.checkNow();
    expect(snap.state).toBe('online');
    expect(snap.versionVerdict).toBe('ok');
    expect(snap.serverVersion).toBe('2.0.10');
  });

  it('a mismatch is re-checked on the normal interval, not the failure backoff', async () => {
    vi.useFakeTimers();
    try {
      const { monitor, calls } = make([OK_OTHER_MAJOR], { clientVersion: '2.0.10', intervalMs: 5000, maxBackoffMs: 8000, offlineAfter: 1 });
      monitor.start();
      await vi.advanceTimersByTimeAsync(0);
      expect(calls).toHaveLength(1);
      expect(monitor.snapshot().state).toBe('version_mismatch');
      await vi.advanceTimersByTimeAsync(5000);
      expect(calls).toHaveLength(2);
      await vi.advanceTimersByTimeAsync(5000);
      expect(calls).toHaveLength(3);
      monitor.stop();
    } finally {
      vi.useRealTimers();
    }
  });
});
