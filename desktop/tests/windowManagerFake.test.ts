// Runs against a FAKED electron module: BrowserWindow, screen and powerMonitor are stand-ins.
// No window opens. These tests check the manager's own rules (bounds, close-to-tray, self-heal, page loads).
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  wins: [] as any[],
  display: { workArea: { x: 0, y: 0, width: 1920, height: 1040 } },
  screenThrows: false,
  idle: 0,
}));

vi.mock('electron', () => {
  class BrowserWindow {
    handlers: Record<string, (...a: any[]) => void> = {};
    opts: any;
    destroyed = false;
    maximized = false;
    visible = true;
    minimized = false;
    bounds = { x: 10, y: 20, width: 1000, height: 700 };
    normal = { x: 50, y: 60, width: 900, height: 600 };
    calls: string[] = [];
    sent: Array<[string, unknown]> = [];
    sendThrows = false;
    webContents: any;
    constructor(opts: any) {
      this.opts = opts;
      const self = this;
      this.webContents = {
        send: (ch: string, payload: unknown) => {
          if (self.sendThrows) throw new Error('navigating');
          self.sent.push([ch, payload]);
        },
        getURL: () => 'http://127.0.0.1:1/x',
        reload: vi.fn(),
        on: vi.fn(),
      };
      h.wins.push(this);
    }
    on(e: string, fn: (...a: any[]) => void) {
      this.handlers[e] = fn;
    }
    isDestroyed() {
      return this.destroyed;
    }
    isMaximized() {
      return this.maximized;
    }
    getBounds() {
      return this.bounds;
    }
    getNormalBounds() {
      return this.normal;
    }
    maximize() {
      this.maximized = true;
      this.calls.push('maximize');
    }
    hide() {
      this.calls.push('hide');
    }
    show() {
      this.calls.push('show');
    }
    restore() {
      this.calls.push('restore');
    }
    focus() {
      this.calls.push('focus');
    }
    isVisible() {
      return this.visible;
    }
    isMinimized() {
      return this.minimized;
    }
    async loadFile(p: string) {
      this.calls.push(`loadFile:${p}`);
    }
    async loadURL(u: string) {
      this.calls.push(`loadURL:${u}`);
    }
  }
  return {
    BrowserWindow,
    screen: {
      getDisplayMatching: () => {
        if (h.screenThrows) throw new Error('no screen');
        return h.display;
      },
      getPrimaryDisplay: () => {
        if (h.screenThrows) throw new Error('no screen');
        return h.display;
      },
    },
    powerMonitor: { getSystemIdleTime: () => h.idle },
  };
});

import { IPC_CHANNELS } from '../src/shared/channels';
import { WindowManager } from '../src/window/windowManager';

const ASSETS = path.resolve('/opt/pc/assets');

function make(over: { saved?: any; isQuitting?: boolean; hasTray?: boolean; log?: (m: string) => void } = {}) {
  const saved: any[] = [];
  const mgr = new WindowManager({
    appVersion: '7.8.9',
    configStore: {
      loadWindowBounds: () => over.saved ?? { width: 1280, height: 800, isMaximized: false },
      saveWindowBounds: (b: unknown) => void saved.push(b),
    } as never,
    preloadPath: '/p/preload.js',
    assetsDir: ASSETS,
    isQuitting: () => over.isQuitting ?? false,
    hasTray: () => over.hasTray ?? true,
    log: over.log,
  });
  return { mgr, saved, any: mgr as any };
}

beforeEach(() => {
  h.wins.length = 0;
  h.screenThrows = false;
  h.idle = 0;
  h.display.workArea = { x: 0, y: 0, width: 1920, height: 1040 };
  delete process.env.PHARMACORE_SELFHEAL_RELOAD;
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('WindowManager.createWindow', () => {
  it('creates one sandboxed window with no Node access and passes the app version to the preload', () => {
    const { mgr } = make();
    const win = mgr.createWindow() as any;
    expect(mgr.createWindow()).toBe(win); // second call reuses it
    expect(h.wins).toHaveLength(1);
    expect(win.opts.webPreferences).toMatchObject({
      preload: '/p/preload.js',
      contextIsolation: true,
      nodeIntegration: false,
      nodeIntegrationInSubFrames: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      additionalArguments: ['--pharmacore-app-version=7.8.9'],
    });
    expect(win.opts).toMatchObject({ minWidth: 760, minHeight: 540, title: 'PharmaCore ERP' });
  });
  it('maximizes a window that was maximized when last closed', () => {
    const { mgr } = make({ saved: { width: 1000, height: 700, isMaximized: true } });
    expect((mgr.createWindow() as any).calls).toContain('maximize');
  });
  it('window getter is null before creation and after the window is destroyed or closed', () => {
    const { mgr } = make();
    expect(mgr.window).toBeNull();
    const win = mgr.createWindow() as any;
    expect(mgr.window).toBe(win);
    win.destroyed = true;
    expect(mgr.window).toBeNull();
    win.destroyed = false;
    win.handlers.closed();
    expect(mgr.window).toBeNull();
  });
});

describe('WindowManager saved position', () => {
  const resolve = (saved: any, area?: any) => {
    if (area) h.display.workArea = area;
    return make().any.resolveVisibleBounds(saved);
  };
  it('keeps a position that is on screen', () => {
    expect(resolve({ x: 100, y: 80, width: 1200, height: 800, isMaximized: false })).toEqual({ x: 100, y: 80, width: 1200, height: 800, isMaximized: false });
  });
  it('drops the position when the saved screen is gone (x beyond the work area)', () => {
    expect(resolve({ x: 3000, y: 100, width: 1200, height: 800, isMaximized: false })).toEqual({ width: 1200, height: 800, isMaximized: false });
    expect(resolve({ x: 100, y: 2000, width: 1200, height: 800, isMaximized: true })).toEqual({ width: 1200, height: 800, isMaximized: true });
  });
  it('edges: 100 px left of the area is still visible, 101 is not', () => {
    expect(resolve({ x: -100, y: 0, width: 800, height: 600, isMaximized: false }).x).toBe(0);
    expect(resolve({ x: -101, y: 0, width: 800, height: 600, isMaximized: false }).x).toBeUndefined();
  });
  it('shrinks a window larger than the work area and pulls it back inside', () => {
    const r = resolve({ x: 500, y: 300, width: 5000, height: 4000, isMaximized: false });
    expect(r).toEqual({ x: 0, y: 0, width: 1920, height: 1040, isMaximized: false });
    const r2 = resolve({ x: 1500, y: 800, width: 800, height: 600, isMaximized: false });
    expect(r2).toMatchObject({ x: 1120, y: 440 });
  });
  it('without a saved position it only clamps the size', () => {
    expect(resolve({ width: 4000, height: 500, isMaximized: false })).toEqual({ width: 1920, height: 500, isMaximized: false });
  });
  it('uses the saved bounds as they are when the screen API fails', () => {
    h.screenThrows = true;
    const saved = { x: 5, y: 5, width: 700, height: 500, isMaximized: false };
    expect(make().any.resolveVisibleBounds(saved)).toBe(saved);
  });
  it('honours a second monitor with a non-zero origin', () => {
    const r = resolve({ x: 2000, y: 100, width: 800, height: 600, isMaximized: false }, { x: 1920, y: 0, width: 1920, height: 1040 });
    expect(r).toMatchObject({ x: 2000, y: 100 });
  });
});

describe('WindowManager saving bounds and closing', () => {
  it('saves 300 ms after the last resize or move, once', () => {
    vi.useFakeTimers();
    const { mgr, saved } = make();
    const win = mgr.createWindow() as any;
    win.handlers.resize();
    vi.advanceTimersByTime(200);
    win.handlers.move();
    vi.advanceTimersByTime(299);
    expect(saved).toHaveLength(0);
    vi.advanceTimersByTime(2);
    expect(saved).toEqual([{ x: 10, y: 20, width: 1000, height: 700, isMaximized: false }]);
    vi.advanceTimersByTime(1000);
    expect(saved).toHaveLength(1);
  });
  it('a maximized window saves its normal bounds, with the maximized flag', () => {
    vi.useFakeTimers();
    const { mgr, saved } = make();
    const win = mgr.createWindow() as any;
    win.maximized = true;
    win.handlers.maximize();
    vi.advanceTimersByTime(301);
    expect(saved).toEqual([{ x: 50, y: 60, width: 900, height: 600, isMaximized: true }]);
  });
  it('closing hides to the tray, and saves bounds first', () => {
    const { mgr, saved } = make({ hasTray: true, isQuitting: false });
    const win = mgr.createWindow() as any;
    const event = { preventDefault: vi.fn() };
    win.handlers.close(event);
    expect(saved).toHaveLength(1);
    expect(event.preventDefault).toHaveBeenCalled();
    expect(win.calls).toContain('hide');
  });
  it('closing really closes when the app is quitting or there is no tray', () => {
    for (const over of [{ isQuitting: true, hasTray: true }, { isQuitting: false, hasTray: false }]) {
      const { mgr } = make(over);
      const win = mgr.createWindow() as any;
      const event = { preventDefault: vi.fn() };
      win.handlers.close(event);
      expect(event.preventDefault).not.toHaveBeenCalled();
      expect(win.calls).not.toContain('hide');
    }
  });
  it('a failing bounds save never throws', () => {
    const { mgr } = make();
    (mgr as any).opts.configStore.saveWindowBounds = () => {
      throw new Error('disk');
    };
    const win = mgr.createWindow() as any;
    expect(() => win.handlers.close({ preventDefault: () => undefined })).not.toThrow();
  });
});

describe('WindowManager self-heal reload', () => {
  const at = (hour: number) => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 11, 9, hour, 0, 0));
  };
  it('reloads once the interval fires between 02:00 and 05:00 when idle over 30 minutes', () => {
    at(3);
    h.idle = 31 * 60;
    const logs: string[] = [];
    const { mgr } = make({ log: (m) => logs.push(m) });
    const win = mgr.createWindow() as any;
    vi.advanceTimersByTime(15 * 60 * 1000);
    expect(win.webContents.reload).toHaveBeenCalledTimes(1);
    expect(logs.some((l) => l.includes('self-heal: off-hours renderer reload (idle 31min)'))).toBe(true);
  });
  it('does not reload when idle 30 minutes or less, or outside 02:00-05:00', () => {
    at(3);
    h.idle = 30 * 60;
    const a = make().mgr.createWindow() as any;
    vi.advanceTimersByTime(15 * 60 * 1000);
    expect(a.webContents.reload).not.toHaveBeenCalled();
    for (const hour of [1, 5, 14]) {
      vi.setSystemTime(new Date(2026, 11, 9, hour, 0, 0));
      h.idle = 99 * 60;
      vi.advanceTimersByTime(15 * 60 * 1000);
    }
    expect(a.webContents.reload).not.toHaveBeenCalled();
  });
  it('can be switched off with PHARMACORE_SELFHEAL_RELOAD=0', () => {
    at(3);
    h.idle = 99 * 60;
    process.env.PHARMACORE_SELFHEAL_RELOAD = '0';
    const win = make().mgr.createWindow() as any;
    vi.advanceTimersByTime(60 * 60 * 1000);
    expect(win.webContents.reload).not.toHaveBeenCalled();
  });
  it('stops when the window is closed', () => {
    at(3);
    h.idle = 99 * 60;
    const win = make().mgr.createWindow() as any;
    win.handlers.closed();
    vi.advanceTimersByTime(60 * 60 * 1000);
    expect(win.webContents.reload).not.toHaveBeenCalled();
  });
  it('does not touch a destroyed window', () => {
    at(3);
    h.idle = 99 * 60;
    const win = make().mgr.createWindow() as any;
    win.destroyed = true;
    vi.advanceTimersByTime(15 * 60 * 1000);
    expect(win.webContents.reload).not.toHaveBeenCalled();
  });
});

describe('WindowManager page loads and messages', () => {
  it('loadSplash loads splash.html, marks the splash, and sends the first status', async () => {
    const { mgr } = make();
    const status = { state: 'starting' } as never;
    await mgr.loadSplash(status);
    const win = h.wins[0];
    expect(win.calls).toContain(`loadFile:${path.join(ASSETS, 'splash.html')}`);
    expect(mgr.isShowingSplash).toBe(true);
    expect(win.sent).toEqual([[IPC_CHANNELS.STATUS_CHANGED, status]]);
  });
  it('loadWizard and loadEngineError load their own pages and count as splash', async () => {
    const { mgr } = make();
    await mgr.loadWizard();
    await mgr.loadEngineError();
    expect(h.wins[0].calls).toEqual([
      `loadFile:${path.join(ASSETS, 'setup-wizard.html')}`,
      `loadFile:${path.join(ASSETS, 'engine-error.html')}`,
    ]);
    expect(mgr.isShowingSplash).toBe(true);
  });
  it('loadApp opens the loopback address and ends the splash', async () => {
    const { mgr } = make();
    await mgr.loadSplash();
    await mgr.loadApp(18421);
    expect(h.wins[0].calls).toContain('loadURL:http://127.0.0.1:18421/');
    expect(mgr.isShowingSplash).toBe(false);
  });
  it('currentUrl is empty with no window and the page address with one', () => {
    const { mgr } = make();
    expect(mgr.currentUrl).toBe('');
    mgr.createWindow();
    expect(mgr.currentUrl).toBe('http://127.0.0.1:1/x');
  });
  it('sendStatus, sendUpdateState and navigate use their own channels', () => {
    const { mgr } = make();
    mgr.createWindow();
    mgr.sendStatus({ state: 'running' } as never);
    mgr.sendUpdateState({ state: 'idle' } as never);
    mgr.navigate('inventory');
    expect(h.wins[0].sent).toEqual([
      [IPC_CHANNELS.STATUS_CHANGED, { state: 'running' }],
      [IPC_CHANNELS.UPDATE_STATE_CHANGED, { state: 'idle' }],
      [IPC_CHANNELS.NAVIGATE, 'inventory'],
    ]);
  });
  it('sends nothing with no window and swallows a renderer that is mid-navigation', () => {
    const { mgr } = make();
    expect(() => {
      mgr.sendStatus({} as never);
      mgr.sendUpdateState({} as never);
      mgr.navigate('x');
      mgr.showAndFocus();
    }).not.toThrow();
    mgr.createWindow();
    h.wins[0].sendThrows = true;
    expect(() => {
      mgr.sendStatus({} as never);
      mgr.sendUpdateState({} as never);
      mgr.navigate('x');
    }).not.toThrow();
  });
  it('showAndFocus shows a hidden window, restores a minimized one, and always focuses', () => {
    const { mgr } = make();
    const win = mgr.createWindow() as any;
    win.visible = false;
    win.minimized = true;
    mgr.showAndFocus();
    expect(win.calls).toEqual(['show', 'restore', 'focus']);
    win.calls.length = 0;
    win.visible = true;
    win.minimized = false;
    mgr.showAndFocus();
    expect(win.calls).toEqual(['focus']);
  });
});

describe('WindowManager icon', () => {
  const spy = (existing: string[]) => vi.spyOn(fs, 'existsSync').mockImplementation((p) => existing.includes(String(p)));
  const png = path.join(ASSETS, 'icon.png');
  const ico = path.join(ASSETS, 'icon.ico');
  it('prefers the platform icon, falls back to png, else none', () => {
    const win32 = process.platform === 'win32';
    const preferred = win32 ? ico : png;
    spy([preferred, png]);
    expect(make().any.resolveIconPath()).toBe(preferred);
    vi.restoreAllMocks();
    spy([png]);
    expect(make().any.resolveIconPath()).toBe(png);
    vi.restoreAllMocks();
    spy([]);
    expect(make().any.resolveIconPath()).toBeUndefined();
  });
});
