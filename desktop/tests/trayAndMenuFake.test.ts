// Runs against a FAKED electron module: Tray, Menu, dialog, shell and nativeImage are stand-ins.
// No tray icon or menu is created. These tests check which handler each item calls and what the text says.
import fs from 'node:fs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  trays: [] as any[],
  trayThrows: false,
  openPath: vi.fn(),
  openExternal: vi.fn(),
  showMessageBox: vi.fn(),
  setApplicationMenu: vi.fn(),
}));

vi.mock('electron', () => {
  class Tray {
    handlers: Record<string, () => void> = {};
    tooltip = '';
    menu: any = null;
    destroyed = false;
    constructor(public icon: unknown) {
      if (h.trayThrows) throw new Error('no tray here');
      h.trays.push(this);
    }
    setToolTip(t: string) {
      this.tooltip = t;
    }
    on(e: string, fn: () => void) {
      this.handlers[e] = fn;
    }
    setContextMenu(m: unknown) {
      this.menu = m;
    }
    destroy() {
      this.destroyed = true;
    }
  }
  return {
    Tray,
    Menu: { buildFromTemplate: (t: unknown) => ({ template: t }), setApplicationMenu: h.setApplicationMenu },
    nativeImage: { createFromPath: (p: string) => ({ from: p }), createEmpty: () => ({ empty: true }) },
    shell: { openPath: h.openPath, openExternal: h.openExternal },
    dialog: { showMessageBox: h.showMessageBox },
    app: { getVersion: () => '9.9.9' },
  };
});

import { setupApplicationMenu, type AppMenuOptions } from '../src/window/menu';
import { TrayManager } from '../src/window/tray';
import type { DesktopEngineStatus } from '../src/shared/types';

const dirs = { userData: '/u', dataDir: '/u/data', backupDir: '/u/backups', logDir: '/u/logs' };
const status = (over: Partial<DesktopEngineStatus> = {}): DesktopEngineStatus => ({
  state: 'running',
  mode: 'local',
  apiUrl: 'http://127.0.0.1:8000',
  restarts: 0,
  version: '1',
  isPackaged: true,
  ...over,
});

beforeEach(() => {
  h.trays.length = 0;
  h.trayThrows = false;
  h.openPath.mockClear();
  h.openExternal.mockClear();
  h.showMessageBox.mockReset();
  h.setApplicationMenu.mockClear();
});
afterEach(() => vi.restoreAllMocks());

function tray() {
  const calls: string[] = [];
  const t = new TrayManager({
    iconPath: '/assets/icon.png',
    getDirs: () => dirs,
    onOpenWindow: () => calls.push('open'),
    onNavigatePos: () => calls.push('pos'),
    onRestartEngine: () => calls.push('restart'),
    onQuit: () => calls.push('quit'),
  });
  return { t, calls };
}
const labels = (m: any) => m.template.map((i: any) => i.label ?? '---');
const item = (m: any, text: string) => m.template.find((i: any) => (i.label ?? '').includes(text));

describe('TrayManager', () => {
  it('is inactive until init, then active with a tooltip, a double-click opener and a menu', () => {
    vi.spyOn(fs, 'existsSync').mockReturnValue(true);
    const { t, calls } = tray();
    expect(t.active).toBe(false);
    t.init();
    expect(t.active).toBe(true);
    const tr = h.trays[0];
    expect(tr.icon).toEqual({ from: '/assets/icon.png' });
    expect(tr.tooltip).toBe('PharmaCore ERP Desktop');
    tr.handlers['double-click']();
    expect(calls).toEqual(['open']);
    expect(tr.menu).not.toBeNull();
  });
  it('uses an empty icon when the file is missing, and init twice makes one tray', () => {
    vi.spyOn(fs, 'existsSync').mockReturnValue(false);
    const { t } = tray();
    t.init();
    t.init();
    expect(h.trays).toHaveLength(1);
    expect(h.trays[0].icon).toEqual({ empty: true });
  });
  it('stays inactive, without throwing, where the system has no tray', () => {
    h.trayThrows = true;
    const { t } = tray();
    expect(() => t.init()).not.toThrow();
    expect(t.active).toBe(false);
    expect(() => t.updateStatus(status())).not.toThrow();
  });
  it('menu items call the right handlers and open the right folders', () => {
    const { t, calls } = tray();
    t.init();
    const m = h.trays[0].menu;
    item(m, 'Open PharmaCore').click();
    item(m, 'POS').click();
    item(m, 'Restart Engine').click();
    item(m, 'Backups Folder').click();
    item(m, 'Logs Folder').click();
    item(m, 'Quit').click();
    expect(calls).toEqual(['open', 'open', 'pos', 'restart', 'quit']);
    expect(h.openPath.mock.calls.map((c) => c[0])).toEqual(['/u/backups', '/u/logs']);
  });
  it('shows the engine status line, disabled, and adds the error reason only in error', () => {
    const { t } = tray();
    t.init();
    const before = labels(h.trays[0].menu).length;
    t.updateStatus(status({ state: 'error', lastError: 'port 8000 busy' }));
    const tr = h.trays[0];
    expect(tr.tooltip).toBe('PharmaCore ERP — ERROR');
    expect(labels(tr.menu)).toHaveLength(before + 1);
    expect(labels(tr.menu).some((l: string) => l.includes('port 8000 busy'))).toBe(true);
    expect(tr.menu.template.find((i: any) => (i.label ?? '').includes('port 8000 busy')).enabled).toBe(false);
    t.updateStatus(status({ state: 'running' }));
    expect(labels(tr.menu)).toHaveLength(before);
  });
  it('destroy removes the tray, and a second destroy does nothing', () => {
    const { t } = tray();
    t.init();
    t.destroy();
    expect(h.trays[0].destroyed).toBe(true);
    expect(t.active).toBe(false);
    expect(() => t.destroy()).not.toThrow();
  });
});

function menuOptions(over: Partial<AppMenuOptions> = {}) {
  const calls: string[] = [];
  const opts: AppMenuOptions = {
    getDirs: () => dirs,
    getStatus: () => status({ state: 'running' }),
    onNavigate: (p) => calls.push(`nav:${p}`),
    onExportBackup: async () => (calls.push('export'), { ok: true }),
    onPrintTestReceipt: async () => ({ ok: true }),
    onOpenCashDrawer: async () => ({ ok: true }),
    onRestartEngine: async () => (calls.push('restart'), { ok: true }),
    onCheckUpdates: async () => ({ updateAvailable: false, currentVersion: '1.0.0' }) as never,
    onBackupNow: async () => ({ ok: true, file: 'b.db' }),
    allowDevTools: false,
    onQuit: () => calls.push('quit'),
    ...over,
  };
  return { opts, calls };
}
const find = (menu: any, section: string, text: string) => {
  const top = menu.template.find((t: any) => t.label.includes(section));
  return top.submenu.find((i: any) => (i.label ?? '').includes(text));
};

describe('setupApplicationMenu', () => {
  it('installs the menu and returns it', () => {
    const { opts } = menuOptions();
    const menu = setupApplicationMenu(opts);
    expect(h.setApplicationMenu).toHaveBeenCalledWith(menu);
    expect(menu.template.map((t: any) => t.label.split(' / ')[1])).toEqual(['File', 'Navigation', 'View', 'Tools', 'Help']);
  });
  it('Ctrl+1 to Ctrl+7 and Ctrl+, go to the pages named in the labels', () => {
    const { opts, calls } = menuOptions();
    const menu = setupApplicationMenu(opts) as any;
    const nav = menu.template[1].submenu.filter((i: any) => i.accelerator);
    expect(nav.map((i: any) => i.accelerator)).toEqual(['CmdOrCtrl+1', 'CmdOrCtrl+2', 'CmdOrCtrl+3', 'CmdOrCtrl+4', 'CmdOrCtrl+5', 'CmdOrCtrl+6', 'CmdOrCtrl+7', 'CmdOrCtrl+,']);
    nav.forEach((i: any) => i.click());
    expect(calls).toEqual(['nav:pos', 'nav:dashboard', 'nav:medicines', 'nav:inventory', 'nav:customers', 'nav:reports', 'nav:shifts', 'nav:settings']);
  });
  it('DevTools appear only when allowed', () => {
    const view = (allow: boolean) => (setupApplicationMenu(menuOptions({ allowDevTools: allow }).opts) as any).template[2].submenu.map((i: any) => i.role).filter(Boolean);
    expect(view(false)).not.toContain('toggleDevTools');
    expect(view(true)).toContain('toggleDevTools');
  });
  it('File menu: export, quit and the folder shortcuts', () => {
    const { opts, calls } = menuOptions();
    const menu = setupApplicationMenu(opts);
    find(menu, 'File', 'Export Backup').click();
    find(menu, 'File', 'Quit').click();
    find(menu, 'File', 'Backups Folder').click();
    find(menu, 'File', 'Logs Folder').click();
    find(menu, 'Tools', 'Data Folder').click();
    expect(calls).toEqual(['export', 'quit']);
    expect(h.openPath.mock.calls.map((c) => c[0])).toEqual(['/u/backups', '/u/logs', '/u/data']);
  });
  it('Back Up Now tells the person the file when it worked and the reason when it did not', async () => {
    const ok = setupApplicationMenu(menuOptions().opts);
    await find(ok, 'File', 'Back Up Now').click();
    expect(h.showMessageBox.mock.calls[0][0]).toMatchObject({ type: 'info' });
    expect(h.showMessageBox.mock.calls[0][0].message).toContain('b.db');
    const bad = setupApplicationMenu(menuOptions({ onBackupNow: async () => ({ ok: false, error: 'disk full' }) }).opts);
    await find(bad, 'File', 'Back Up Now').click();
    expect(h.showMessageBox.mock.calls[1][0]).toMatchObject({ type: 'error' });
    expect(h.showMessageBox.mock.calls[1][0].message).toContain('disk full');
    const skipped = setupApplicationMenu(menuOptions({ onBackupNow: async () => ({ ok: false, skipped: 'This PC is a terminal.' }) }).opts);
    await find(skipped, 'File', 'Back Up Now').click();
    expect(h.showMessageBox.mock.calls[2][0].message).toContain('This PC is a terminal.');
  });
  it('print test receipt and cash drawer warn only on failure', async () => {
    const good = setupApplicationMenu(menuOptions().opts);
    await find(good, 'Tools', 'Print Test Receipt').click();
    await find(good, 'Tools', 'Open Cash Drawer').click();
    expect(h.showMessageBox).not.toHaveBeenCalled();
    const bad = setupApplicationMenu(
      menuOptions({ onPrintTestReceipt: async () => ({ ok: false, error: 'offline' }), onOpenCashDrawer: async () => ({ ok: false }) }).opts,
    );
    await find(bad, 'Tools', 'Print Test Receipt').click();
    await find(bad, 'Tools', 'Open Cash Drawer').click();
    expect(h.showMessageBox.mock.calls[0][0]).toMatchObject({ type: 'warning', detail: 'offline' });
    expect(h.showMessageBox.mock.calls[1][0]).toMatchObject({ type: 'warning', detail: '' });
  });
  it('restart engine item calls the handler', () => {
    const { opts, calls } = menuOptions();
    find(setupApplicationMenu(opts), 'Tools', 'Restart Local Engine').click();
    expect(calls).toEqual(['restart']);
  });
  it('Check for Updates: new version offers the release page and opens it on the first button', async () => {
    h.showMessageBox.mockResolvedValue({ response: 0 });
    const info = { updateAvailable: true, latestVersion: '2.1.0', currentVersion: '2.0.0', releaseUrl: 'https://github.com/x/r', notes: 'fixes' };
    const menu = setupApplicationMenu(menuOptions({ onCheckUpdates: async () => info as never }).opts);
    await find(menu, 'Help', 'Check for Updates').click();
    const arg = h.showMessageBox.mock.calls[0][0];
    expect(arg.message).toBe('يتوفر إصدار جديد: v2.1.0 (الحالي: v2.0.0)');
    expect(arg.detail).toBe('fixes');
    expect(arg.buttons).toHaveLength(2);
    expect(h.openExternal).toHaveBeenCalledWith('https://github.com/x/r');
  });
  it('closing the update dialog does not open the browser; no release url means a single OK button', async () => {
    h.showMessageBox.mockResolvedValue({ response: 1 });
    const withUrl = { updateAvailable: true, latestVersion: '2.1.0', currentVersion: '2.0.0', releaseUrl: 'https://x/r' };
    await find(setupApplicationMenu(menuOptions({ onCheckUpdates: async () => withUrl as never }).opts), 'Help', 'Check').click();
    expect(h.openExternal).not.toHaveBeenCalled();
    h.showMessageBox.mockResolvedValue({ response: 0 });
    const noUrl = { updateAvailable: true, latestVersion: '2.1.0', currentVersion: '2.0.0' };
    await find(setupApplicationMenu(menuOptions({ onCheckUpdates: async () => noUrl as never }).opts), 'Help', 'Check').click();
    expect(h.showMessageBox.mock.calls[1][0].buttons).toHaveLength(1);
    expect(h.openExternal).not.toHaveBeenCalled();
  });
  it('Check for Updates: up to date, and a failed check, say so', async () => {
    await find(setupApplicationMenu(menuOptions().opts), 'Help', 'Check').click();
    expect(h.showMessageBox.mock.calls[0][0]).toMatchObject({ type: 'info' });
    expect(h.showMessageBox.mock.calls[0][0].message).toContain('v1.0.0');
    const failed = menuOptions({ onCheckUpdates: async () => ({ updateAvailable: false, currentVersion: '1.0.0', error: 'offline' }) as never });
    await find(setupApplicationMenu(failed.opts), 'Help', 'Check').click();
    expect(h.showMessageBox.mock.calls[1][0]).toMatchObject({ type: 'warning', detail: 'offline' });
  });
  it('About shows version, mode, API target and data folder', () => {
    const { opts } = menuOptions({ getStatus: () => status({ mode: 'lan', state: 'lan', apiUrl: 'http://192.168.1.5:8000' }) });
    find(setupApplicationMenu(opts), 'Help', 'About').click();
    const arg = h.showMessageBox.mock.calls[0][0];
    expect(arg.message).toBe('PharmaCore ERP v9.9.9');
    expect(arg.detail).toContain('Mode: LAN (lan)');
    expect(arg.detail).toContain('API Target: http://192.168.1.5:8000');
    expect(arg.detail).toContain('Data Dir: /u');
  });
});
