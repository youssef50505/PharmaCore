// These tests run against a FAKED electron module (vi.mock('electron')). No Electron process starts.
// Each one checks the app's own logic around the electron calls, not Electron itself.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => {
  const notifications: Array<{ opts: { title: string; body: string }; handlers: Record<string, () => void>; shown: boolean }> = [];
  return {
    notifications,
    supported: { value: true },
    throwOnShow: { value: false },
    openExternal: vi.fn(),
    appHandlers: {} as Record<string, (...a: any[]) => void>,
    defaultSession: {
      setPermissionRequestHandler: vi.fn(),
      setPermissionCheckHandler: vi.fn(),
      setDevicePermissionHandler: vi.fn(),
      webRequest: { onBeforeRequest: vi.fn() },
    },
    tracing: {
      startRecording: vi.fn(),
      stopRecording: vi.fn(),
    },
    appVersion: '3.4.5',
    isPackaged: true,
  };
});

vi.mock('electron', () => {
  class Notification {
    static isSupported() {
      return h.supported.value;
    }
    handlers: Record<string, () => void> = {};
    entry: (typeof h.notifications)[number];
    constructor(opts: { title: string; body: string }) {
      this.entry = { opts, handlers: this.handlers, shown: false };
      h.notifications.push(this.entry);
    }
    on(event: string, fn: () => void) {
      this.handlers[event] = fn;
    }
    show() {
      if (h.throwOnShow.value) throw new Error('no notification service');
      this.entry.shown = true;
    }
  }
  return {
    Notification,
    shell: { openExternal: h.openExternal },
    session: { defaultSession: h.defaultSession },
    contentTracing: h.tracing,
    contextBridge: { exposeInMainWorld: vi.fn() },
    ipcRenderer: { invoke: vi.fn(), on: vi.fn(), removeListener: vi.fn(), send: vi.fn() },
    app: { getVersion: () => h.appVersion, get isPackaged() { return h.isPackaged; } },
  };
});

vi.mock('electron-updater', () => ({ autoUpdater: { marker: 'autoUpdater', on: vi.fn(), removeAllListeners: vi.fn() } }));

import { maybeStartMemoryTrace } from '../src/diagnostics/memtrace';
import { installSoakNavStdin } from '../src/diagnostics/soakNavStdin';
import { readAppVersion } from '../src/preload';
import { installSecurityPolicy } from '../src/security/install';
import { createUpdateInstaller } from '../src/updater/wire';
import { UpdateInstaller } from '../src/updater/installer';
import { createEngineAlertHandler } from '../src/window/notifier';
import type { DesktopEngineStatus } from '../src/shared/types';

const status = (state: DesktopEngineStatus['state'], lastError?: string): DesktopEngineStatus => ({
  state,
  mode: 'local',
  apiUrl: '',
  restarts: 0,
  lastError,
  version: '1',
  isPackaged: true,
});

beforeEach(() => {
  h.notifications.length = 0;
  h.supported.value = true;
  h.throwOnShow.value = false;
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('createEngineAlertHandler (fake Notification)', () => {
  it('shows one notification when the engine falls into error, with the reason as its body', () => {
    const click = vi.fn();
    const handle = createEngineAlertHandler(click);
    handle(status('running'));
    expect(h.notifications).toHaveLength(0);
    handle(status('error', 'port 8000 is in use'));
    expect(h.notifications).toHaveLength(1);
    expect(h.notifications[0].opts.title).toBe('محرك فارما كور توقف / PharmaCore engine stopped');
    expect(h.notifications[0].opts.body).toContain('port 8000 is in use');
    expect(h.notifications[0].shown).toBe(true);
    h.notifications[0].handlers.click();
    expect(click).toHaveBeenCalledTimes(1);
  });
  it('stays quiet while the engine remains in error, and alerts again after it recovers and fails', () => {
    const handle = createEngineAlertHandler(() => undefined);
    handle(status('error', 'a'));
    handle(status('error', 'a'));
    expect(h.notifications).toHaveLength(1);
    handle(status('running'));
    handle(status('error', 'b'));
    expect(h.notifications).toHaveLength(2);
  });
  it('does nothing when the system has no notifications', () => {
    h.supported.value = false;
    createEngineAlertHandler(() => undefined)(status('error', 'x'));
    expect(h.notifications).toHaveLength(0);
  });
  it('never lets a notification failure break engine supervision', () => {
    h.throwOnShow.value = true;
    expect(() => createEngineAlertHandler(() => undefined)(status('error', 'x'))).not.toThrow();
  });
});

describe('installSecurityPolicy (fake app and session)', () => {
  function install() {
    const handlers: Record<string, (...a: any[]) => void> = {};
    const app = { on: (e: string, fn: (...a: any[]) => void) => void (handlers[e] = fn) };
    const logs: string[] = [];
    installSecurityPolicy(app as never, { getLoopbackPort: () => 8123, assetsDir: '/a' }, (m) => logs.push(m));
    return { handlers, logs };
  }
  it('hardens the default session once', () => {
    h.defaultSession.setPermissionRequestHandler.mockClear();
    install();
    expect(h.defaultSession.setPermissionRequestHandler).toHaveBeenCalledTimes(1);
    expect(h.defaultSession.setPermissionCheckHandler).toHaveBeenCalled();
    expect(h.defaultSession.webRequest.onBeforeRequest).toHaveBeenCalled();
  });
  it('never accepts a certificate error', () => {
    const { handlers } = install();
    const event = { preventDefault: vi.fn() };
    const callback = vi.fn();
    handlers['certificate-error'](event, {}, 'https://x', 'ERR', {}, callback);
    expect(event.preventDefault).toHaveBeenCalled();
    expect(callback).toHaveBeenCalledWith(false);
  });
  it('locks down every web contents created later, sending allowed links to the browser', () => {
    const { handlers } = install();
    const on: Record<string, (...a: any[]) => void> = {};
    let windowOpen: ((d: { url: string }) => unknown) | undefined;
    handlers['web-contents-created']({}, { on: (e: string, fn: (...a: any[]) => void) => void (on[e] = fn), setWindowOpenHandler: (f: never) => void (windowOpen = f) });
    expect(windowOpen!({ url: 'https://wa.me/20100' })).toEqual({ action: 'deny' });
    expect(h.openExternal).toHaveBeenCalledWith('https://wa.me/20100');
    const prevent = vi.fn();
    on['will-navigate']({ preventDefault: prevent }, 'https://evil.example/');
    expect(prevent).toHaveBeenCalled();
  });
});

describe('readAppVersion', () => {
  it('reads the version the main process passed as an argument', () => {
    expect(readAppVersion(['electron', '--pharmacore-app-version=2.0.11', '--x'])).toBe('2.0.11');
    expect(readAppVersion(['--pharmacore-app-version= 1.2.3-rc.1+b5 '])).toBe('1.2.3-rc.1+b5');
  });
  it('gives an empty string for a missing, empty or unsafe value', () => {
    expect(readAppVersion([])).toBe('');
    expect(readAppVersion(['--pharmacore-app-version='])).toBe('');
    expect(readAppVersion(['--pharmacore-app-version=1.0 <script>'])).toBe('');
    expect(readAppVersion(['--pharmacore-app-version=' + '1'.repeat(41)])).toBe('');
    expect(readAppVersion(['--pharmacore-app-version=' + '1'.repeat(40)])).toBe('1'.repeat(40));
  });
});

describe('maybeStartMemoryTrace (fake contentTracing)', () => {
  const OLD = { ...process.env };
  afterEach(() => {
    process.env = { ...OLD };
    h.tracing.startRecording.mockReset();
    h.tracing.stopRecording.mockReset();
  });
  it('does nothing unless PHARMACORE_MEMTRACE is set', () => {
    delete process.env.PHARMACORE_MEMTRACE;
    maybeStartMemoryTrace(vi.fn());
    expect(h.tracing.startRecording).not.toHaveBeenCalled();
  });
  it('records, then saves the trace to the path after the configured seconds', async () => {
    vi.useFakeTimers();
    process.env.PHARMACORE_MEMTRACE = '/tmp/trace.json';
    process.env.PHARMACORE_MEMTRACE_SECONDS = '2';
    h.tracing.startRecording.mockResolvedValue(undefined);
    h.tracing.stopRecording.mockResolvedValue('/tmp/trace.json');
    const log: string[] = [];
    maybeStartMemoryTrace((m) => log.push(m));
    await vi.advanceTimersByTimeAsync(0);
    expect(log).toEqual(['memtrace: recording 2s -> /tmp/trace.json']);
    await vi.advanceTimersByTimeAsync(2000);
    expect(h.tracing.stopRecording).toHaveBeenCalledWith('/tmp/trace.json');
    expect(log[1]).toBe('memtrace: saved /tmp/trace.json');
  });
  it('defaults to 300 seconds', async () => {
    vi.useFakeTimers();
    process.env.PHARMACORE_MEMTRACE = '/tmp/t.json';
    delete process.env.PHARMACORE_MEMTRACE_SECONDS;
    h.tracing.startRecording.mockResolvedValue(undefined);
    const log: string[] = [];
    maybeStartMemoryTrace((m) => log.push(m));
    await vi.advanceTimersByTimeAsync(0);
    expect(log[0]).toBe('memtrace: recording 300s -> /tmp/t.json');
  });
  it('logs a failed start and a failed stop instead of throwing', async () => {
    vi.useFakeTimers();
    process.env.PHARMACORE_MEMTRACE = '/tmp/t.json';
    process.env.PHARMACORE_MEMTRACE_SECONDS = '1';
    h.tracing.startRecording.mockRejectedValueOnce(new Error('no tracing'));
    const log: string[] = [];
    maybeStartMemoryTrace((m) => log.push(m));
    await vi.advanceTimersByTimeAsync(0);
    expect(log).toEqual(['memtrace: start failed Error: no tracing']);

    h.tracing.startRecording.mockResolvedValueOnce(undefined);
    h.tracing.stopRecording.mockRejectedValueOnce(new Error('disk'));
    maybeStartMemoryTrace((m) => log.push(m));
    await vi.advanceTimersByTimeAsync(1100);
    expect(log[log.length - 1]).toBe('memtrace: stop failed Error: disk');
  });
});

describe('installSoakNavStdin', () => {
  const OLD = process.env.PHARMACORE_SOAK_STDIN_NAV;
  afterEach(() => {
    if (OLD === undefined) delete process.env.PHARMACORE_SOAK_STDIN_NAV;
    else process.env.PHARMACORE_SOAK_STDIN_NAV = OLD;
  });
  it('does nothing unless PHARMACORE_SOAK_STDIN_NAV is 1', () => {
    const spy = vi.spyOn(process.stdin, 'on');
    delete process.env.PHARMACORE_SOAK_STDIN_NAV;
    installSoakNavStdin(vi.fn(), vi.fn());
    expect(spy).not.toHaveBeenCalled();
  });
  it('turns "nav <page>" lines into navigations, across chunk boundaries, and ignores everything else', () => {
    process.env.PHARMACORE_SOAK_STDIN_NAV = '1';
    let onData: ((c: string) => void) | undefined;
    vi.spyOn(process.stdin, 'setEncoding').mockReturnValue(process.stdin);
    vi.spyOn(process.stdin, 'resume').mockReturnValue(process.stdin);
    vi.spyOn(process.stdin, 'on').mockImplementation(((e: string, fn: (c: string) => void) => {
      if (e === 'data') onData = fn;
      return process.stdin;
    }) as never);
    const nav = vi.fn();
    const log = vi.fn();
    installSoakNavStdin(nav, log);
    expect(log).toHaveBeenCalledWith(expect.stringContaining('soak stdin nav driver listening on'));
    onData!('nav inven');
    expect(nav).not.toHaveBeenCalled();
    onData!('tory\nnav pos\r\nnav BAD PAGE\nrm -rf\nnav a-b-1\n');
    expect(nav.mock.calls.map((c) => c[0])).toEqual(['inventory', 'pos', 'a-b-1']);
    onData!('nav ' + 'x'.repeat(33) + '\n');
    expect(nav).toHaveBeenCalledTimes(3);
  });
});

describe('createUpdateInstaller (fake app and electron-updater)', () => {
  it('wires the installer to the app version, the saved feed address and the window', () => {
    const sendUpdateState = vi.fn();
    const backupNow = vi.fn(async () => undefined);
    const logs: string[] = [];
    const installer = createUpdateInstaller({
      configStore: { loadConfig: () => ({ updateFeedUrl: 'https://updates.example/feed' }) } as never,
      getWindowManager: () => ({ sendUpdateState }) as never,
      backupNow,
      log: (m) => logs.push(m),
    });
    expect(installer).toBeInstanceOf(UpdateInstaller);
    const opts = (installer as unknown as { opts: Record<string, any> }).opts;
    expect(opts.updater.marker).toBe('autoUpdater');
    const pick = (k: string) => opts[k];
    expect(pick('currentVersion')).toBe('3.4.5');
    expect(pick('isPackaged')).toBe(true);
    expect(pick('getFeedUrl')()).toBe('https://updates.example/feed');
    expect(pick('beforeInstall')).toBe(backupNow);
    pick('onState')({ state: 'ready' });
    expect(sendUpdateState).toHaveBeenCalledWith({ state: 'ready' });
  });
  it('does not fail when there is no window yet', () => {
    const installer = createUpdateInstaller({
      configStore: { loadConfig: () => ({ updateFeedUrl: '' }) } as never,
      getWindowManager: () => null,
      backupNow: async () => undefined,
      log: () => undefined,
    });
    const onState = (installer as unknown as { opts: Record<string, any> }).opts.onState;
    expect(() => onState({ state: 'idle' })).not.toThrow();
  });
});
