import { describe, expect, it } from 'vitest';
import { installCrashRecovery, installProcessGuards } from '../src/window/crashRecovery';

function fakeContents() {
  const handlers: Record<string, (...args: any[]) => void> = {};
  let reloads = 0;
  return {
    contents: {
      on(event: string, listener: (...args: any[]) => void) { handlers[event] = listener; },
      reload() { reloads++; },
    } as any,
    fire: (event: string, ...args: unknown[]) => handlers[event](...args),
    reloads: () => reloads,
  };
}

describe('installCrashRecovery', () => {
  it('reloads the page after a crash and logs the reason', () => {
    const logs: string[] = [];
    const f = fakeContents();
    installCrashRecovery(f.contents, { log: (m) => logs.push(m) });
    f.fire('render-process-gone', {}, { reason: 'crashed', exitCode: 11 });
    expect(f.reloads()).toBe(1);
    expect(logs[0]).toContain('reason=crashed');
  });

  it('ignores a clean exit', () => {
    const f = fakeContents();
    installCrashRecovery(f.contents, { log: () => {} });
    f.fire('render-process-gone', {}, { reason: 'clean-exit', exitCode: 0 });
    expect(f.reloads()).toBe(0);
  });

  it('stops reloading after too many crashes in a short time, then recovers once they are spread out', () => {
    let t = 0;
    let gaveUp = 0;
    const f = fakeContents();
    installCrashRecovery(f.contents, { log: () => {}, now: () => t, maxReloads: 2, windowMs: 1000, onGiveUp: () => gaveUp++ });
    for (let i = 0; i < 4; i++) { f.fire('render-process-gone', {}, { reason: 'oom', exitCode: 1 }); t += 100; }
    expect(f.reloads()).toBe(2);
    expect(gaveUp).toBe(2);
    t += 5000;
    f.fire('render-process-gone', {}, { reason: 'oom', exitCode: 1 });
    expect(f.reloads()).toBe(3);
  });

  it('does not reload a destroyed window and survives a reload that throws', () => {
    const logs: string[] = [];
    const f = fakeContents();
    f.contents.isDestroyed = () => true;
    installCrashRecovery(f.contents, { log: (m) => logs.push(m) });
    f.fire('render-process-gone', {}, { reason: 'crashed', exitCode: 1 });
    expect(f.reloads()).toBe(0);

    const g = fakeContents();
    g.contents.reload = () => { throw new Error('boom'); };
    installCrashRecovery(g.contents, { log: (m) => logs.push(m) });
    expect(() => g.fire('render-process-gone', {}, { reason: 'crashed', exitCode: 1 })).not.toThrow();
    expect(logs.some((m) => m.includes('boom'))).toBe(true);
  });

  it('logs unresponsive and responsive', () => {
    const logs: string[] = [];
    const f = fakeContents();
    installCrashRecovery(f.contents, { log: (m) => logs.push(m) });
    f.fire('unresponsive');
    f.fire('responsive');
    expect(logs).toEqual(['Window is not responding', 'Window is responding again']);
  });
});

describe('installProcessGuards', () => {
  it('logs uncaught errors and rejections instead of throwing', () => {
    const logs: string[] = [];
    const handlers: Record<string, (x: unknown) => void> = {};
    installProcessGuards({ on: (e: string, l: any) => { handlers[e] = l; return process; } } as any, (m) => logs.push(m));
    handlers.uncaughtException(new Error('bad'));
    handlers.unhandledRejection('why');
    expect(logs[0]).toContain('Uncaught exception');
    expect(logs[0]).toContain('bad');
    expect(logs[1]).toBe('Unhandled rejection: why');
  });

  it('hands the error to the reporter when one is wired in', () => {
    const logs: string[] = [];
    const reported: unknown[] = [];
    const handlers: Record<string, (x: unknown) => void> = {};
    installProcessGuards(
      { on: (e: string, l: any) => { handlers[e] = l; return process; } } as any,
      (m) => logs.push(m),
      (err) => reported.push(err),
    );
    const boom = new Error('bad');
    handlers.uncaughtException(boom);
    handlers.unhandledRejection('why');
    expect(reported).toEqual([boom, 'why']);
    expect(logs.length).toBe(2);
  });
});
