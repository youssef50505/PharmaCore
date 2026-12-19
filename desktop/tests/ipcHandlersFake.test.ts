// Runs against a FAKED electron module (ipcMain, dialog, shell) and stubbed hardware, disk-export and network
// modules. The handlers' own wiring is real: sender checks, validation, config saves, engine restarts, wizard calls.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  registered: new Map<string, (event: any, ...args: any[]) => unknown>(),
  openPath: vi.fn(async (_p: string) => ''),
  showOpenDialog: vi.fn(),
}));

vi.mock('electron', () => ({
  ipcMain: { handle: (c: string, fn: (e: any, ...a: any[]) => unknown) => void h.registered.set(c, fn) },
  dialog: { showOpenDialog: h.showOpenDialog },
  shell: { openPath: h.openPath },
}));

const hw = vi.hoisted(() => ({
  listPrinters: vi.fn(async () => [{ name: 'P', displayName: 'P', isDefault: true }]),
  printSilent: vi.fn(async () => ({ ok: true })),
  printReceiptHtml: vi.fn(async () => ({ ok: true })),
  openCashDrawer: vi.fn(async () => ({ ok: true })),
  printRawEscPos: vi.fn(async () => ({ ok: true })),
  exportBackupToDisk: vi.fn(async () => ({ ok: true })),
  listLocalBackups: vi.fn(() => [{ name: 'a.db' }]),
  saveDiagnosticsToDisk: vi.fn(async () => ({ ok: true })),
  discoverLanServers: vi.fn(async () => [{ url: 'http://192.168.1.5:8000' }]),
  httpHealthCheck: vi.fn(async () => ({ ok: true, latencyMs: 12, detail: 'fine' })),
  readLogTail: vi.fn(() => 'log lines'),
}));

vi.mock('../src/hardware/printer', async (orig) => ({
  ...(await orig<typeof import('../src/hardware/printer')>()),
  listPrinters: hw.listPrinters,
  printSilent: hw.printSilent,
  printReceiptHtml: hw.printReceiptHtml,
  openCashDrawer: hw.openCashDrawer,
  printRawEscPos: hw.printRawEscPos,
}));
vi.mock('../src/backup/localBackup', () => ({ exportBackupToDisk: hw.exportBackupToDisk, listLocalBackups: hw.listLocalBackups }));
vi.mock('../src/diagnostics/shareDiagnostics', () => ({ saveDiagnosticsToDisk: hw.saveDiagnosticsToDisk }));
vi.mock('../src/server/discovery', async (orig) => ({ ...(await orig<typeof import('../src/server/discovery')>()), discoverLanServers: hw.discoverLanServers }));
vi.mock('../src/sidecar/health', () => ({ httpHealthCheck: hw.httpHealthCheck }));
vi.mock('../src/logging/logger', async (orig) => ({ ...(await orig<typeof import('../src/logging/logger')>()), readLogTail: hw.readLogTail }));

import { ConfigStore } from '../src/config/store';
import { registerIpcHandlers, type IpcHandlerDeps } from '../src/ipc/handlers';
import { UntrustedSenderError } from '../src/ipc/guard';
import { IPC_CHANNELS } from '../src/shared/channels';

let dir: string;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-ipc-'));
  h.registered.clear();
  for (const fn of [...Object.values(hw), h.openPath, h.showOpenDialog]) (fn as ReturnType<typeof vi.fn>).mockClear();
});
afterEach(() => fs.rmSync(dir, { recursive: true, force: true }));

const TRUSTED = { senderFrame: { url: 'http://127.0.0.1:8123/' } };
const WIZARD = { senderFrame: { url: 'file:///wizard.html' } };

function setup(over: Partial<IpcHandlerDeps> = {}, state: { status?: string; splash?: boolean; port?: number } = {}) {
  const configStore = new ConfigStore(dir);
  const calls: string[] = [];
  const sidecar = {
    setDirs: vi.fn(),
    start: vi.fn(async () => void calls.push('start')),
    getStatus: vi.fn(() => ({ state: state.status ?? 'running', apiUrl: 'http://127.0.0.1:18420' })),
    upgradeNow: vi.fn(async () => ({ ok: true })),
  };
  const win = { webContents: { isDestroyed: () => false }, isDestroyed: () => false };
  const windowManager = { window: win, isShowingSplash: state.splash ?? false, loadApp: vi.fn(async () => void calls.push('loadApp')) };
  const scanner = { enable: vi.fn(() => ({ ok: true, enabled: true })), disable: vi.fn(() => ({ ok: true, enabled: false })) };
  const backupScheduler = { getStatus: vi.fn(() => ({ mode: 'on' })), runNow: vi.fn(async () => ({ ok: true })) };
  const updater = { checkForUpdates: vi.fn(async () => ({ checked: true })) };
  const logs: string[] = [];
  const deps = {
    configStore,
    sidecar,
    windowManager,
    updater,
    getLoopbackPort: () => state.port ?? 8123,
    appVersion: '2.0.0',
    scannerCapture: scanner,
    isTrustedSender: (e: any) => e?.senderFrame?.url?.startsWith('http://127.0.0.1:8123') ?? false,
    isWizardSender: (e: any) => e?.senderFrame?.url === 'file:///wizard.html',
    backupScheduler,
    runSetup: vi.fn(async () => ({ ok: true })),
    isPackaged: true,
    pickFolderFn: undefined,
    log: (m: string) => logs.push(m),
    ...over,
  } as unknown as IpcHandlerDeps;
  registerIpcHandlers(deps);
  const call = (channel: string, event: unknown, ...args: unknown[]) => h.registered.get(channel)!(event, ...args);
  return { call, configStore, sidecar, windowManager, scanner, backupScheduler, updater, logs, calls, deps };
}

describe('registerIpcHandlers: who may call', () => {
  it('registers every channel once', () => {
    setup();
    const want = [
      'GET_CONFIG', 'SAVE_CONFIG', 'GET_STATUS', 'LIST_PRINTERS', 'PRINT_SILENT', 'PRINT_RECEIPT_HTML', 'PRINT_TEST_RECEIPT',
      'OPEN_CASH_DRAWER', 'OPEN_PATH', 'GET_LOGS', 'LIST_LOCAL_BACKUPS', 'EXPORT_BACKUP_TO_DISK', 'SAVE_DIAGNOSTICS_TO_DISK',
      'CHECK_CONNECTION', 'DISCOVER_LAN_SERVERS', 'RESTART_BACKEND', 'CHECK_FOR_UPDATES', 'UPDATE_GET_STATE', 'UPDATE_CHECK',
      'UPDATE_DOWNLOAD', 'UPDATE_INSTALL', 'GET_PRINTER_CALIBRATION', 'SAVE_PRINTER_CALIBRATION', 'PRINT_CALIBRATION_SLIP',
      'SCANNER_DIAGNOSE', 'SCANNER_SET_CAPTURE', 'GET_BACKUP_STATUS', 'BACKUP_NOW', 'RUN_SAFE_UPGRADE',
      'SETUP_GET_STATE', 'SETUP_PICK_FOLDER', 'SETUP_CHECK_FOLDER', 'SETUP_COMPLETE', 'SETUP_SAVE_DRAFT',
    ] as const;
    for (const k of want) expect(h.registered.has(IPC_CHANNELS[k]), k).toBe(true);
    expect(h.registered.size).toBe(want.length);
  });
  it('refuses an untrusted page before running anything, and logs it', () => {
    const s = setup();
    const evil = { senderFrame: { url: 'https://evil.example/' } };
    expect(() => s.call(IPC_CHANNELS.GET_CONFIG, evil)).toThrow(UntrustedSenderError);
    expect(() => s.call(IPC_CHANNELS.BACKUP_NOW, evil)).toThrow(UntrustedSenderError);
    expect(s.backupScheduler.runNow).not.toHaveBeenCalled();
    expect(s.logs.some((l) => l.startsWith('Refused') && l.includes('an untrusted page'))).toBe(true);
  });
  it('the wizard channels accept only the wizard page, and the app channels do not accept the wizard page', () => {
    const s = setup();
    expect(() => s.call(IPC_CHANNELS.SETUP_GET_STATE, TRUSTED)).toThrow(UntrustedSenderError);
    expect(() => s.call(IPC_CHANNELS.GET_CONFIG, WIZARD)).toThrow(UntrustedSenderError);
    expect(s.call(IPC_CHANNELS.SETUP_GET_STATE, WIZARD)).toMatchObject({ isPackaged: true, version: '2.0.0' });
  });
});

describe('registerIpcHandlers: settings and engine', () => {
  it('SAVE_CONFIG with a bad value returns the code, params and message and saves nothing', async () => {
    const s = setup();
    const before = s.configStore.loadConfig();
    const r = (await s.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, { localPort: 80 })) as any;
    expect(r).toMatchObject({ ok: false, code: 'port_range' });
    expect(r.params).toMatchObject({ min: 1025, max: 65535 });
    expect(s.configStore.loadConfig()).toEqual(before);
    expect(s.sidecar.start).not.toHaveBeenCalled();
    expect(s.logs.some((l) => l.startsWith('save-config refused (port_range)'))).toBe(true);
  });
  it('SAVE_CONFIG throws for a refusal that has no code (a bug, not an operator error)', async () => {
    const s = setup();
    await expect(s.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, 'not an object')).rejects.toThrow('settings must be an object');
  });
  it('SAVE_CONFIG that changes the port restarts the engine and says so', async () => {
    const s = setup();
    const r = (await s.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, { localPort: 19999 })) as any;
    expect(r).toMatchObject({ ok: true, restarted: true });
    expect(r.config.localPort).toBe(19999);
    expect(s.sidecar.start).toHaveBeenCalledTimes(1);
    expect(s.sidecar.setDirs).toHaveBeenCalled();
  });
  it('SAVE_CONFIG that changes only a printer leaves the engine alone', async () => {
    const s = setup();
    const r = (await s.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, { printerName: 'EPSON' })) as any;
    expect(r).toMatchObject({ ok: true, restarted: false });
    expect(s.sidecar.start).not.toHaveBeenCalled();
  });
  it('SAVE_CONFIG opens the app when the splash is still up and the engine is running', async () => {
    const s = setup({}, { splash: true });
    await s.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, { printerName: 'X' });
    expect(s.windowManager.loadApp).toHaveBeenCalledWith(8123);
    const t = setup({}, { splash: true, status: 'error' });
    await t.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, { printerName: 'X' });
    expect(t.windowManager.loadApp).not.toHaveBeenCalled();
    const u = setup({}, { splash: true, port: 0 });
    await u.call(IPC_CHANNELS.SAVE_CONFIG, TRUSTED, { printerName: 'X' });
    expect(u.windowManager.loadApp).not.toHaveBeenCalled();
  });
  it('GET_CONFIG and GET_STATUS read the stores', () => {
    const s = setup();
    expect(s.call(IPC_CHANNELS.GET_CONFIG, TRUSTED)).toEqual(s.configStore.loadConfig());
    expect(s.call(IPC_CHANNELS.GET_STATUS, TRUSTED)).toMatchObject({ state: 'running' });
  });
  it('RESTART_BACKEND starts the engine, opens the app from the splash, and reports a failure as text', async () => {
    const s = setup({}, { splash: true });
    expect(await s.call(IPC_CHANNELS.RESTART_BACKEND, TRUSTED)).toEqual({ ok: true });
    expect(s.calls).toEqual(['start', 'loadApp']);
    s.sidecar.start.mockRejectedValueOnce(new Error('port busy'));
    expect(await s.call(IPC_CHANNELS.RESTART_BACKEND, TRUSTED)).toEqual({ ok: false, error: 'port busy' });
    s.sidecar.start.mockRejectedValueOnce('weird');
    expect(await s.call(IPC_CHANNELS.RESTART_BACKEND, TRUSTED)).toEqual({ ok: false, error: 'Failed to start backend' });
  });
  it('RUN_SAFE_UPGRADE: a refused upgrade does not start the engine; success starts it and opens the app', async () => {
    const s = setup({}, { splash: true });
    s.sidecar.upgradeNow.mockResolvedValueOnce({ ok: false, error: 'LAN terminal' } as never);
    expect(await s.call(IPC_CHANNELS.RUN_SAFE_UPGRADE, TRUSTED)).toEqual({ ok: false, error: 'LAN terminal' });
    expect(s.sidecar.start).not.toHaveBeenCalled();
    expect(await s.call(IPC_CHANNELS.RUN_SAFE_UPGRADE, TRUSTED)).toEqual({ ok: true });
    expect(s.calls).toEqual(['start', 'loadApp']);
    s.sidecar.start.mockRejectedValueOnce(new Error('no start'));
    expect(await s.call(IPC_CHANNELS.RUN_SAFE_UPGRADE, TRUSTED)).toEqual({ ok: false, error: 'no start' });
  });
  it('updates: with no installer every update channel answers "not available"', () => {
    const s = setup();
    const na = { state: 'error', currentVersion: '2.0.0', error: 'Updates are not available' };
    for (const c of [IPC_CHANNELS.UPDATE_GET_STATE, IPC_CHANNELS.UPDATE_CHECK, IPC_CHANNELS.UPDATE_DOWNLOAD]) expect(s.call(c, TRUSTED)).toEqual(na);
    expect(s.call(IPC_CHANNELS.UPDATE_INSTALL, TRUSTED)).toEqual({ ok: false, error: 'Updates are not available' });
  });
  it('updates: with an installer each channel calls its method; CHECK_FOR_UPDATES uses the saved feed', async () => {
    const inst = { getState: vi.fn(() => 'S'), check: vi.fn(() => 'C'), download: vi.fn(() => 'D'), install: vi.fn(() => 'I') };
    const s = setup({ updateInstaller: inst as never });
    expect([IPC_CHANNELS.UPDATE_GET_STATE, IPC_CHANNELS.UPDATE_CHECK, IPC_CHANNELS.UPDATE_DOWNLOAD, IPC_CHANNELS.UPDATE_INSTALL].map((c) => s.call(c, TRUSTED))).toEqual(['S', 'C', 'D', 'I']);
    await s.call(IPC_CHANNELS.CHECK_FOR_UPDATES, TRUSTED);
    expect(s.updater.checkForUpdates).toHaveBeenCalledWith('2.0.0', s.configStore.loadConfig().updateFeedUrl);
  });
});

describe('registerIpcHandlers: printing, drawer and files', () => {
  it('LIST_PRINTERS passes the configured printer; PRINT_SILENT validates options and uses the configured printer as default', async () => {
    const s = setup();
    s.configStore.saveConfig({ printerName: 'EPSON' });
    await s.call(IPC_CHANNELS.LIST_PRINTERS, TRUSTED);
    expect(hw.listPrinters).toHaveBeenCalledWith(s.windowManager.window.webContents, 'EPSON');
    await s.call(IPC_CHANNELS.PRINT_SILENT, TRUSTED, { copies: 3 });
    expect(hw.printSilent).toHaveBeenCalledWith(s.windowManager.window.webContents, { deviceName: undefined, copies: 3 }, 'EPSON');
    await expect(s.call(IPC_CHANNELS.PRINT_SILENT, TRUSTED, { copies: 99 })).rejects.toThrow('copies must be a whole number from 1 to 10');
  });
  it('PRINT_RECEIPT_HTML refuses non-text, and uses the calibration margins when none are given', async () => {
    const s = setup();
    await expect(s.call(IPC_CHANNELS.PRINT_RECEIPT_HTML, TRUSTED, 42)).rejects.toThrow('receipt must be text');
    await s.call(IPC_CHANNELS.PRINT_RECEIPT_HTML, TRUSTED, '<p>x</p>', { copies: 2 });
    const [html, opts] = hw.printReceiptHtml.mock.calls[0] as unknown as [string, { copies: number; margins: unknown }];
    expect(html).toBe('<p>x</p>');
    expect(opts.copies).toBe(2);
    const calibration = s.call(IPC_CHANNELS.GET_PRINTER_CALIBRATION, TRUSTED) as { margins: unknown };
    expect(opts.margins).toEqual(calibration.margins);
    await s.call(IPC_CHANNELS.PRINT_RECEIPT_HTML, TRUSTED, '<p>y</p>', { margins: { leftMm: 3 } });
    expect((hw.printReceiptHtml.mock.calls[1] as any)[1].margins).toEqual({ leftMm: 3 });
  });
  it('PRINT_TEST_RECEIPT: paper width from the options, else the saved config; never kicks the drawer', async () => {
    const s = setup();
    s.configStore.saveConfig({ paperWidthMm: 58, printerName: 'XP' });
    await s.call(IPC_CHANNELS.PRINT_TEST_RECEIPT, TRUSTED);
    expect((hw.printReceiptHtml.mock.calls[0] as any)[1]).toEqual({ deviceName: 'XP', paperWidthMm: 58, openDrawer: false });
    await s.call(IPC_CHANNELS.PRINT_TEST_RECEIPT, TRUSTED, { paperWidthMm: 80, deviceName: 'Other' });
    expect((hw.printReceiptHtml.mock.calls[1] as any)[1]).toEqual({ deviceName: 'Other', paperWidthMm: 80, openDrawer: false });
  });
  it('OPEN_CASH_DRAWER uses the given name, else the configured printer', async () => {
    const s = setup();
    s.configStore.saveConfig({ printerName: 'EPSON' });
    await s.call(IPC_CHANNELS.OPEN_CASH_DRAWER, TRUSTED);
    await s.call(IPC_CHANNELS.OPEN_CASH_DRAWER, TRUSTED, 'Drawer2');
    expect(hw.openCashDrawer.mock.calls.map((c) => c[0])).toEqual(['EPSON', 'Drawer2']);
  });
  it('OPEN_PATH opens the named folder and returns the error text when the shell fails', async () => {
    const s = setup();
    const dirs = s.configStore.getUserDataDirs();
    expect(await s.call(IPC_CHANNELS.OPEN_PATH, TRUSTED, 'logs')).toEqual({ ok: true });
    expect(h.openPath).toHaveBeenCalledWith(dirs.logDir);
    h.openPath.mockResolvedValueOnce('Folder missing');
    expect(await s.call(IPC_CHANNELS.OPEN_PATH, TRUSTED, 'data')).toEqual({ ok: false, error: 'Folder missing' });
    await expect(s.call(IPC_CHANNELS.OPEN_PATH, TRUSTED, '../etc')).rejects.toThrow('folder must be one of backups, logs, data');
  });
  it('GET_LOGS defaults to 200 lines of the chosen log; LIST_LOCAL_BACKUPS reads the backup folder', async () => {
    const s = setup();
    const dirs = s.configStore.getUserDataDirs();
    await s.call(IPC_CHANNELS.GET_LOGS, TRUSTED, 'backend');
    expect(hw.readLogTail).toHaveBeenCalledWith(dirs.logDir, 'backend', 200);
    expect(await s.call(IPC_CHANNELS.LIST_LOCAL_BACKUPS, TRUSTED)).toEqual([{ name: 'a.db' }]);
    expect(hw.listLocalBackups).toHaveBeenCalledWith(dirs.backupDir);
  });
  it('EXPORT_BACKUP_TO_DISK refuses a file name with a folder in it', async () => {
    const s = setup();
    await expect(s.call(IPC_CHANNELS.EXPORT_BACKUP_TO_DISK, TRUSTED, '../x.db')).rejects.toThrow('file name must not contain a folder');
    expect(hw.exportBackupToDisk).not.toHaveBeenCalled();
    await s.call(IPC_CHANNELS.EXPORT_BACKUP_TO_DISK, TRUSTED, 'a.db');
    expect((hw.exportBackupToDisk.mock.calls[0] as any)[0]).toMatchObject({ filename: 'a.db', backupDir: s.configStore.getUserDataDirs().backupDir });
  });
  it('SAVE_DIAGNOSTICS_TO_DISK accepts only a JSON object string and a text name', async () => {
    const s = setup();
    expect(await s.call(IPC_CHANNELS.SAVE_DIAGNOSTICS_TO_DISK, TRUSTED, 'not json')).toEqual({ ok: false, error: 'Invalid diagnostics bundle' });
    expect(await s.call(IPC_CHANNELS.SAVE_DIAGNOSTICS_TO_DISK, TRUSTED, 5)).toEqual({ ok: false, error: 'Invalid diagnostics bundle' });
    expect(await s.call(IPC_CHANNELS.SAVE_DIAGNOSTICS_TO_DISK, TRUSTED, ' {"a":1}', 7)).toEqual({ ok: false, error: 'Invalid file name' });
    expect(hw.saveDiagnosticsToDisk).not.toHaveBeenCalled();
    await s.call(IPC_CHANNELS.SAVE_DIAGNOSTICS_TO_DISK, TRUSTED, '{"a":1}', 'diag.json');
    expect(hw.saveDiagnosticsToDisk).toHaveBeenCalledWith(expect.objectContaining({ json: '{"a":1}', suggestedName: 'diag.json' }));
  });
});

describe('registerIpcHandlers: network, calibration, scanner, backups', () => {
  it('CHECK_CONNECTION validates the address and returns ok, latency and detail only', async () => {
    const s = setup();
    expect(await s.call(IPC_CHANNELS.CHECK_CONNECTION, TRUSTED, 'http://192.168.1.5:8000')).toEqual({ ok: true, latencyMs: 12, detail: 'fine' });
    expect(hw.httpHealthCheck).toHaveBeenCalledWith('http://192.168.1.5:8000', 5000);
    await expect(s.call(IPC_CHANNELS.CHECK_CONNECTION, TRUSTED, 'ftp://x')).rejects.toThrow('server address');
  });
  it('DISCOVER_LAN_SERVERS defaults to port 8000 and refuses a bad port', async () => {
    const s = setup();
    await s.call(IPC_CHANNELS.DISCOVER_LAN_SERVERS, TRUSTED);
    await s.call(IPC_CHANNELS.DISCOVER_LAN_SERVERS, TRUSTED, 9000);
    expect(hw.discoverLanServers.mock.calls.map((c) => c[0])).toEqual([8000, 9000]);
    await expect(s.call(IPC_CHANNELS.DISCOVER_LAN_SERVERS, TRUSTED, 0)).rejects.toThrow();
  });
  it('calibration: the paper width always comes from the saved config, not from the patch', () => {
    const s = setup();
    s.configStore.saveConfig({ paperWidthMm: 58 });
    const saved = s.call(IPC_CHANNELS.SAVE_PRINTER_CALIBRATION, TRUSTED, { paperWidthMm: 80, horizontalOffsetDots: 12 }) as any;
    expect(saved.paperWidthMm).toBe(58);
    expect(saved.horizontalOffsetDots).toBe(12);
    const got = s.call(IPC_CHANNELS.GET_PRINTER_CALIBRATION, TRUSTED) as any;
    expect(got).toMatchObject({ paperWidthMm: 58, horizontalOffsetDots: 12 });
    expect(() => s.call(IPC_CHANNELS.SAVE_PRINTER_CALIBRATION, TRUSTED, { horizontalOffsetDots: 999 })).toThrow('offset must be a whole number from 0 to 64');
  });
  it('PRINT_CALIBRATION_SLIP prints HTML by default and raw ESC/POS in raw mode', async () => {
    const s = setup();
    s.configStore.saveConfig({ printerName: 'XP' });
    await s.call(IPC_CHANNELS.PRINT_CALIBRATION_SLIP, TRUSTED);
    expect(hw.printReceiptHtml).toHaveBeenCalledTimes(1);
    expect((hw.printReceiptHtml.mock.calls[0] as any)[1]).toMatchObject({ deviceName: 'XP', openDrawer: false });
    s.call(IPC_CHANNELS.SAVE_PRINTER_CALIBRATION, TRUSTED, { rawMode: true });
    await s.call(IPC_CHANNELS.PRINT_CALIBRATION_SLIP, TRUSTED);
    expect(hw.printRawEscPos).toHaveBeenCalledTimes(1);
    const [bytes, opts] = hw.printRawEscPos.mock.calls[0] as unknown as [Buffer, { deviceName: string; documentName: string }];
    expect(Buffer.isBuffer(bytes)).toBe(true);
    expect(bytes.subarray(0, 2).toString('hex')).toBe('1b40');
    expect(opts).toEqual({ deviceName: 'XP', documentName: 'PharmaCore Calibration Slip' });
  });
  it('SCANNER_DIAGNOSE validates the samples; SCANNER_SET_CAPTURE enables, disables, and defaults to disabled', () => {
    const s = setup();
    expect(() => s.call(IPC_CHANNELS.SCANNER_DIAGNOSE, TRUSTED, 'x')).toThrow('samples must be a list');
    expect(s.call(IPC_CHANNELS.SCANNER_DIAGNOSE, TRUSTED, [])).toBeDefined();
    s.call(IPC_CHANNELS.SCANNER_SET_CAPTURE, TRUSTED, true);
    expect(s.scanner.enable).toHaveBeenCalledTimes(1);
    s.call(IPC_CHANNELS.SCANNER_SET_CAPTURE, TRUSTED, false);
    s.call(IPC_CHANNELS.SCANNER_SET_CAPTURE, TRUSTED);
    expect(s.scanner.disable).toHaveBeenCalledTimes(2);
    expect(() => s.call(IPC_CHANNELS.SCANNER_SET_CAPTURE, TRUSTED, 'yes')).toThrow('enabled must be true or false');
  });
  it('backup channels call the scheduler; BACKUP_NOW is a manual run', async () => {
    const s = setup();
    expect(s.call(IPC_CHANNELS.GET_BACKUP_STATUS, TRUSTED)).toEqual({ mode: 'on' });
    await s.call(IPC_CHANNELS.BACKUP_NOW, TRUSTED);
    expect(s.backupScheduler.runNow).toHaveBeenCalledWith('manual');
  });
});

describe('registerIpcHandlers: setup wizard channels', () => {
  it('SETUP_PICK_FOLDER returns the chosen folder or cancelled', async () => {
    const picked = setup({ pickFolderFn: async () => 'D:\\Backups' });
    expect(await picked.call(IPC_CHANNELS.SETUP_PICK_FOLDER, WIZARD)).toEqual({ ok: true, path: 'D:\\Backups' });
    const cancelled = setup({ pickFolderFn: async () => null });
    expect(await cancelled.call(IPC_CHANNELS.SETUP_PICK_FOLDER, WIZARD)).toEqual({ ok: false, cancelled: true });
  });
  it('SETUP_PICK_FOLDER without a test hook opens the native dialog on the window, and treats cancel and empty as cancelled', async () => {
    const s = setup();
    h.showOpenDialog.mockResolvedValueOnce({ canceled: false, filePaths: ['E:\\bk'] });
    expect(await s.call(IPC_CHANNELS.SETUP_PICK_FOLDER, WIZARD)).toEqual({ ok: true, path: 'E:\\bk' });
    expect(h.showOpenDialog.mock.calls[0][0]).toBe(s.windowManager.window);
    expect(h.showOpenDialog.mock.calls[0][1].properties).toEqual(['openDirectory', 'createDirectory']);
    h.showOpenDialog.mockResolvedValueOnce({ canceled: true, filePaths: [] });
    expect(await s.call(IPC_CHANNELS.SETUP_PICK_FOLDER, WIZARD)).toEqual({ ok: false, cancelled: true });
    h.showOpenDialog.mockResolvedValueOnce({ canceled: false, filePaths: [] });
    expect(await s.call(IPC_CHANNELS.SETUP_PICK_FOLDER, WIZARD)).toEqual({ ok: false, cancelled: true });
  });
  it('SETUP_PICK_FOLDER with no window opens the dialog without a parent', async () => {
    const s = setup();
    (s.windowManager as { window: unknown }).window = null;
    h.showOpenDialog.mockResolvedValueOnce({ canceled: false, filePaths: ['F:\\x'] });
    await s.call(IPC_CHANNELS.SETUP_PICK_FOLDER, WIZARD);
    expect(h.showOpenDialog.mock.calls[0]).toHaveLength(1);
  });
  it('SETUP_CHECK_FOLDER refuses a relative path and probes a real one', () => {
    const s = setup();
    expect(() => s.call(IPC_CHANNELS.SETUP_CHECK_FOLDER, WIZARD, 'relative/path')).toThrow('backup folder must be a full path');
    expect(() => s.call(IPC_CHANNELS.SETUP_CHECK_FOLDER, WIZARD, '')).toThrow('backup folder is required');
    const ok = s.call(IPC_CHANNELS.SETUP_CHECK_FOLDER, WIZARD, path.join(dir, 'probe')) as any;
    expect(ok.ok).toBe(true);
  });
  it('SETUP_COMPLETE validates the input before running setup', async () => {
    const s = setup();
    expect(() => s.call(IPC_CHANNELS.SETUP_COMPLETE, WIZARD, 'junk')).toThrow();
    expect(s.deps.runSetup).not.toHaveBeenCalled();
  });
  it('SETUP_SAVE_DRAFT stores the non-secret fields and never the password', () => {
    const s = setup();
    expect(s.call(IPC_CHANNELS.SETUP_SAVE_DRAFT, WIZARD, { ownerUsername: 'nour', ownerPassword: 'secret-pass-1' })).toEqual({ ok: true });
    const raw = fs.readFileSync(path.join(s.configStore.getUserDataDirs().userData, 'setup-state.json'), 'utf-8');
    expect(raw).toContain('nour');
    expect(raw).not.toContain('secret-pass-1');
  });
});
