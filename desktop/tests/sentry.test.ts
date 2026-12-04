import { describe, expect, it } from 'vitest';
import {
  REDACTED,
  __resetMonitoringForTests,
  captureException,
  initDesktopMonitoring,
  isSdkLoaded,
  readDsn,
  scrubEvent,
} from '../src/monitoring/sentry';
import { installErrorReporting } from '../src/monitoring/install';

/** Values a report must never carry: a patient name, a phone number, a token, an IP, a Windows user path, a PC name. */
const SENTINELS = [
  'منى عبد الرحمن',
  '01001234567',
  'Bearer abc123secret',
  '192.168.1.44',
  'C:\\Users\\hala',
  'PHARMACORE-ADMIN-PC',
  'session=cookievalue',
];

const HOSTILE_STACK = [
  'TypeError: cannot read customer منى عبد الرحمن 01001234567 Bearer abc123secret from 192.168.1.44 session=cookievalue',
  '    at saleTotal (C:\\Users\\hala\\AppData\\Local\\Programs\\PharmaCore\\resources\\app.asar\\dist\\main.js:42:13)',
  '    at main (C:\\Users\\hala\\AppData\\Local\\Programs\\PharmaCore\\resources\\app.asar\\dist\\main.js:88:5)',
].join('\n');

function hostileError(): Error {
  const err = new TypeError(SENTINELS.slice(0, 5).join(' '));
  err.stack = HOSTILE_STACK;
  return err;
}

describe('Sentry is off unless the owner turns it on', () => {
  it('does not load the SDK and reports nothing without a DSN', async () => {
    const logs: string[] = [];
    const on = await initDesktopMonitoring({ version: '9.9.9', env: {}, log: (m) => logs.push(m) });
    expect(on).toBe(false);
    expect(isSdkLoaded()).toBe(false);
    expect(() => captureException(hostileError())).not.toThrow();
    expect(logs).toEqual([]);
  });

  it('treats an empty or malformed DSN as off', async () => {
    expect(readDsn({ PHARMACORE_SENTRY_DSN: '' })).toBe('');
    expect(readDsn({ PHARMACORE_SENTRY_DSN: '   ' })).toBe('');
    expect(readDsn({ PHARMACORE_SENTRY_DSN: 'not-a-dsn' })).toBe('');
    expect(readDsn({ PHARMACORE_SENTRY_DSN: 'https://key@example.invalid/42' })).toBe('https://key@example.invalid/42');
    const on = await initDesktopMonitoring({ version: '9.9.9', env: { PHARMACORE_SENTRY_DSN: 'not-a-dsn' } });
    expect(on).toBe(false);
    expect(isSdkLoaded()).toBe(false);
  });
});

describe('the event allow-list', () => {
  it('keeps the exception type, the app-relative frame and the line, and drops everything else', () => {
    const scrubbed = scrubEvent({
      event_id: 'abc',
      timestamp: 1,
      platform: 'node',
      level: 'error',
      release: 'pharmacore-desktop@9.9.9',
      environment: 'production',
      message: 'customer منى عبد الرحمن 01001234567',
      transaction: 'GET /api/customers/4821/debt',
      user: { id: 7, username: 'hala', ip_address: '192.168.1.44' },
      request: { url: 'http://127.0.0.1:18420/api/x?token=abc123secret', headers: { cookie: 'session=cookievalue' } },
      breadcrumbs: [{ message: 'opened patient منى عبد الرحمن' }],
      extra: { patient: 'منى عبد الرحمن', phone: '01001234567' },
      modules: { secret: '1' },
      server_name: 'PHARMACORE-ADMIN-PC',
      tags: { host: 'PHARMACORE-ADMIN-PC' },
      contexts: { runtime: { name: 'node', version: '22.1.0' }, os: { name: 'Windows_NT', version: '10.0' }, device: { name: 'PHARMACORE-ADMIN-PC' } },
      exception: {
        values: [
          {
            type: 'TypeError',
            value: 'cannot read customer منى عبد الرحمن 01001234567',
            mechanism: { data: { path: 'C:\\Users\\hala' } },
            stacktrace: {
              frames: [
                { filename: 'C:\\Users\\hala\\AppData\\Local\\Programs\\PharmaCore\\resources\\app.asar\\dist\\main.js', function: 'saleTotal', lineno: 42, colno: 13, vars: { name: 'منى عبد الرحمن' } },
                { filename: 'node:internal/process/task_queues', function: 'processTicksAndRejections', lineno: 95 },
              ],
            },
          },
        ],
      },
    });
    const text = JSON.stringify(scrubbed);
    for (const sentinel of SENTINELS) expect(text).not.toContain(sentinel);
    expect(scrubbed.server_name).toBe('pharmacore');
    expect(scrubbed.message).toBe(REDACTED);
    expect(scrubbed.transaction).toBe('GET /api/customers/N/debt');
    expect(scrubbed.exception.values[0].type).toBe('TypeError');
    expect(scrubbed.exception.values[0].value).toBe(REDACTED);
    const frames = scrubbed.exception.values[0].stacktrace.frames;
    expect(frames[0]).toMatchObject({ filename: 'dist/main.js', function: 'saleTotal', lineno: 42 });
    expect(frames[1].filename).toBe('node:internal/process/task_queues');
    expect(scrubbed.user).toBeUndefined();
    expect(scrubbed.request).toBeUndefined();
    expect(scrubbed.breadcrumbs).toBeUndefined();
    expect(scrubbed.extra).toBeUndefined();
    expect(scrubbed.tags).toBeUndefined();
    expect(scrubbed.contexts.device).toBeUndefined();
    expect(scrubbed.contexts.runtime).toEqual({ name: 'node', version: '22.1.0' });
  });
});

describe('end to end through the real SDK', () => {
  it('sends a report with no patient data in it when a DSN is set', async () => {
    __resetMonitoringForTests();
    const captured: any[] = [];
    const transport = () => ({
      send: async (envelope: any) => {
        captured.push(envelope);
        return { statusCode: 200 };
      },
      flush: async () => true,
    });
    const on = await initDesktopMonitoring({
      version: '9.9.9',
      env: { PHARMACORE_SENTRY_DSN: 'https://publickey@example.invalid/42', PHARMACORE_SENTRY_ENVIRONMENT: 'pilot' },
      transport,
    });
    expect(on).toBe(true);
    expect(isSdkLoaded()).toBe(true);

    captureException(hostileError());
    const Sentry = await import('@sentry/node');
    await Sentry.flush(2000);

    expect(captured.length).toBeGreaterThan(0);
    const text = JSON.stringify(captured);
    for (const sentinel of SENTINELS) expect(text, `report leaked ${sentinel}`).not.toContain(sentinel);
    expect(text).toContain('pharmacore-desktop@9.9.9');
    expect(text).toContain('pilot');
    expect(text).toContain('TypeError');
    expect(text).toContain('dist/main.js');
    expect(text).not.toContain('AppData');
    expect(text).not.toContain('main.js:42:13');
  });
});

describe('installErrorReporting', () => {
  it('installs the crash guards and stays off without a DSN', async () => {
    const logs: { level: string; message: string }[] = [];
    const handlers: Record<string, (x: unknown) => void> = {};
    const logger = {
      info: (m: string) => logs.push({ level: 'info', message: m }),
      error: (m: string) => logs.push({ level: 'error', message: m }),
    };
    const on = await installErrorReporting({
      version: '9.9.9',
      env: {},
      logger,
      proc: { on: (event: string, listener: any) => { handlers[event] = listener; return process; } } as any,
    });
    expect(on).toBe(false);
    expect(logs).toEqual([]);
    handlers.uncaughtException(new Error('engine refused to start'));
    expect(logs[0].level).toBe('error');
    expect(logs[0].message).toContain('engine refused to start');
  });
});
