import { afterEach, describe, expect, it, vi } from 'vitest';
import { buildReport, parseStack, reportError, resetClientMonitoring, startClientMonitoring } from './monitoring';

const STACK = [
  'TypeError: cannot read customer Mona Hassan 01012345678',
  '    at renderSale (http://127.0.0.1:18420/assets/index-abc123.js:42:13)',
  '    at http://127.0.0.1:18420/assets/index-abc123.js:88:5',
  '    at Array.map (<anonymous>)',
].join('\n');

function okFetch() {
  return vi.fn(() => Promise.resolve({ ok: true } as unknown as Response)) as unknown as typeof fetch & { mock: any };
}

afterEach(() => {
  resetClientMonitoring();
  vi.restoreAllMocks();
});

describe('parseStack', () => {
  it('keeps the frame location and the function, and never the message', () => {
    const frames = parseStack(STACK);
    expect(frames[0]).toEqual({ filename: 'http://127.0.0.1:18420/assets/index-abc123.js', function: 'renderSale', lineno: 42 });
    expect(frames[1].function).toBe('');
    expect(JSON.stringify(frames)).not.toContain('Mona');
  });

  it('stops at twenty frames', () => {
    const long = ['Error: x', ...Array.from({ length: 40 }, (_, i) => `    at f${i} (http://h/a.js:${i}:1)`)].join('\n');
    expect(parseStack(long)).toHaveLength(20);
  });
});

describe('reportError', () => {
  it('posts only the type, the frames, the route and the level', () => {
    const fetcher = okFetch();
    reportError(new TypeError('patient Mona Hassan 01012345678'), fetcher);
    expect(fetcher).toHaveBeenCalledTimes(1);
    const [url, init] = (fetcher as any).mock.calls[0];
    expect(url).toBe('/api/monitoring/client-event');
    const body = JSON.parse(init.body);
    expect(Object.keys(body).sort()).toEqual(['frames', 'level', 'route', 'type']);
    expect(body.type).toBe('TypeError');
    expect(init.body).not.toContain('Mona');
    expect(init.body).not.toContain('01012345678');
  });

  it('drops the query string from the route', () => {
    const report = buildReport(new Error('x'), '/customers/4821?name=Mona');
    expect(report.route).toBe('/customers/4821');
  });

  it('sends the same failure once and caps a broken page at ten reports', () => {
    const fetcher = okFetch();
    const repeated = new TypeError('same place');
    reportError(repeated, fetcher);
    reportError(repeated, fetcher);
    expect(fetcher).toHaveBeenCalledTimes(1);
    for (let i = 0; i < 20; i++) {
      const err = new Error('x');
      err.name = `Different${i}`;
      reportError(err, fetcher);
    }
    expect(fetcher).toHaveBeenCalledTimes(10);
  });

  it('never throws into the page when the engine is unreachable', () => {
    const fetcher = vi.fn(() => Promise.reject(new Error('offline'))) as unknown as typeof fetch;
    expect(() => reportError(new Error('x'), fetcher)).not.toThrow();
    const throwing = (() => { throw new Error('no network stack'); }) as unknown as typeof fetch;
    expect(() => reportError(new Error('y'), throwing)).not.toThrow();
  });
});

describe('startClientMonitoring', () => {
  // A plain EventTarget: dispatching an ErrorEvent with an error on a real window makes the test runner rethrow it.
  function errorEvent(error: unknown): Event {
    const event = new Event('error');
    Object.defineProperty(event, 'error', { value: error });
    return event;
  }

  it('reports an uncaught error and stops when unsubscribed', () => {
    const fetcher = okFetch();
    const target = new EventTarget();
    const stop = startClientMonitoring(target as unknown as Window, fetcher);
    target.dispatchEvent(errorEvent(new TypeError('boom')));
    expect(fetcher).toHaveBeenCalledTimes(1);
    stop();
    target.dispatchEvent(errorEvent(new TypeError('boom again')));
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('reports an unhandled rejection', () => {
    const fetcher = okFetch();
    const target = new EventTarget();
    const stop = startClientMonitoring(target as unknown as Window, fetcher);
    const event = new Event('unhandledrejection');
    Object.defineProperty(event, 'reason', { value: new TypeError('async boom') });
    target.dispatchEvent(event);
    stop();
    expect(fetcher).toHaveBeenCalledTimes(1);
    const body = JSON.parse((fetcher as any).mock.calls[0][1].body);
    expect(body.type).toBe('TypeError');
  });
});
