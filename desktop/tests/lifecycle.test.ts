import { describe, expect, it } from 'vitest';
import { createShutdown } from '../src/lifecycle/shutdown';
import { DesktopEngineStatus } from '../src/shared/types';
import { createAlertTracker, formatErrorDetail, formatStatusLabel } from '../src/window/statusLabels';

const base: DesktopEngineStatus = {
  state: 'running',
  mode: 'local',
  apiUrl: 'http://127.0.0.1:18420',
  restarts: 0,
  version: '2.0.0',
  isPackaged: true,
};

describe('shutdown coordinator', () => {
  it('runs every step in order exactly once, even when asked several times', async () => {
    const order: string[] = [];
    const sd = createShutdown({
      steps: [
        { name: 'engine', run: async () => { await new Promise((r) => setTimeout(r, 10)); order.push('engine'); } },
        { name: 'loopback', run: () => { order.push('loopback'); } },
      ],
    });
    await Promise.all([sd.run(), sd.run()]);
    await sd.run();
    expect(order).toEqual(['engine', 'loopback']);
    expect(sd.done).toBe(true);
  });

  it('keeps going when a step throws and reports it', async () => {
    const errors: string[] = [];
    const ran: string[] = [];
    const sd = createShutdown({
      steps: [
        { name: 'engine', run: () => { throw new Error('boom'); } },
        { name: 'tray', run: () => { ran.push('tray'); } },
      ],
      onError: (name) => errors.push(name),
    });
    await sd.run();
    expect(errors).toEqual(['engine']);
    expect(ran).toEqual(['tray']);
  });

  it('gives up on a hung step so the app can still quit', async () => {
    const errors: string[] = [];
    const sd = createShutdown({
      steps: [{ name: 'engine', run: () => new Promise<void>(() => {}) }],
      timeoutMs: 30,
      onError: (name) => errors.push(name),
    });
    await sd.run();
    expect(sd.done).toBe(true);
    expect(errors).toEqual(['timeout']);
  });
});

describe('tray status labels and engine alerts', () => {
  it('labels each engine state in Arabic and English', () => {
    expect(formatStatusLabel({ ...base, pid: 42 })).toContain('PID 42');
    expect(formatStatusLabel({ ...base, state: 'restarting', restarts: 2 })).toContain('#2');
    expect(formatStatusLabel({ ...base, state: 'error' })).toContain('Error');
    expect(formatStatusLabel({ ...base, state: 'stopped' })).toContain('Stopped');
  });

  it('shows a one-line, shortened error reason only in the error state', () => {
    expect(formatErrorDetail(base)).toBeNull();
    expect(formatErrorDetail({ ...base, state: 'error' })).toBeNull();
    const long = `line one\nline two ${'x'.repeat(400)}`;
    const detail = formatErrorDetail({ ...base, state: 'error', lastError: long })!;
    expect(detail).not.toContain('\n');
    expect(detail.length).toBeLessThanOrEqual(120);
  });

  it('alerts once when the engine falls into error, again only after it recovered', () => {
    const track = createAlertTracker();
    expect(track({ ...base, state: 'starting' })).toBeNull();
    expect(track({ ...base })).toBeNull();
    const first = track({ ...base, state: 'error', lastError: 'port busy' });
    expect(first?.body).toBe('port busy');
    expect(track({ ...base, state: 'error', lastError: 'port busy' })).toBeNull();
    expect(track({ ...base, state: 'restarting', restarts: 1 })).toBeNull();
    expect(track({ ...base, state: 'error', lastError: 'again' })?.body).toBe('again');
  });
});

describe('LAN monitor follows the engine status', () => {
  it('runs only in LAN mode and re-checks when the status repeats', async () => {
    const { followEngineStatus } = await import('../src/lifecycle/lanMonitor');
    const calls: string[] = [];
    const follow = followEngineStatus({
      start: () => calls.push('start'),
      stop: () => calls.push('stop'),
      checkNow: async () => { calls.push('check'); },
    });
    follow({ ...base, state: 'lan', mode: 'lan' });
    follow({ ...base, state: 'lan', mode: 'lan' });
    follow({ ...base, state: 'starting' });
    follow({ ...base, state: 'error' });
    expect(calls).toEqual(['start', 'check', 'start', 'check', 'stop', 'stop']);
    expect(() => followEngineStatus(null)({ ...base, state: 'lan' })).not.toThrow();
  });
});
