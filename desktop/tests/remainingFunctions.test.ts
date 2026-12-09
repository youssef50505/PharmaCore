import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_CONFIG } from '../src/config/store';
import { clampCopies, printSilent } from '../src/hardware/printer';
import { RotatingFileLogger, resolveLogFilePath } from '../src/logging/logger';
import { SidecarManager } from '../src/sidecar/manager';
import { DesktopUpdater } from '../src/updater/autoUpdater';

const temp: string[] = [];
afterEach(() => {
  while (temp.length) fs.rmSync(temp.pop()!, { recursive: true, force: true });
});

// The print dialog is a stub web contents; no printer is touched.
function fakeContents(result: { success: boolean; reason?: string }, destroyed = false) {
  const print = vi.fn((_opts: unknown, cb: (ok: boolean, reason: string) => void) => cb(result.success, result.reason ?? ''));
  return { contents: { isDestroyed: () => destroyed, print } as never, print };
}

describe('printSilent', () => {
  it('refuses when there is no window or it is gone', async () => {
    expect(await printSilent(null)).toEqual({ ok: false, error: 'Window unavailable' });
    expect(await printSilent(undefined)).toEqual({ ok: false, error: 'Window unavailable' });
    expect(await printSilent(fakeContents({ success: true }, true).contents)).toEqual({ ok: false, error: 'Window unavailable' });
  });
  it('prints silently with background, no margins, the chosen printer and copies', async () => {
    const f = fakeContents({ success: true });
    expect(await printSilent(f.contents, { deviceName: ' EPSON TM-T20 ', copies: 2 }, 'DEFAULT')).toEqual({ ok: true });
    expect(f.print.mock.calls[0][0]).toEqual({
      silent: true,
      printBackground: true,
      deviceName: 'EPSON TM-T20',
      copies: 2,
      margins: { marginType: 'none' },
    });
  });
  it('falls back to the configured printer, then to the system default (undefined)', async () => {
    const a = fakeContents({ success: true });
    await printSilent(a.contents, {}, ' Configured ');
    expect((a.print.mock.calls[0][0] as { deviceName?: string }).deviceName).toBe('Configured');
    const b = fakeContents({ success: true });
    await printSilent(b.contents, { deviceName: '   ' }, '');
    expect((b.print.mock.calls[0][0] as { deviceName?: string }).deviceName).toBeUndefined();
  });
  it('clamps copies to 1..10 and reports the failure reason', async () => {
    expect([clampCopies(undefined), clampCopies(0), clampCopies(-3), clampCopies(2.9), clampCopies(99), clampCopies(NaN)]).toEqual([1, 1, 1, 2, 10, 1]);
    const f = fakeContents({ success: false, reason: 'out of paper' });
    expect(await printSilent(f.contents, { copies: 50 })).toEqual({ ok: false, error: 'out of paper' });
    expect((f.print.mock.calls[0][0] as { copies: number }).copies).toBe(10);
    expect(await printSilent(fakeContents({ success: false }).contents)).toEqual({ ok: false, error: 'Print cancelled or failed' });
  });
});

function sidecar(over: { isPackaged?: boolean } = {}) {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-sc-'));
  temp.push(userData);
  const mk = (n: string) => {
    const d = path.join(userData, n);
    fs.mkdirSync(d, { recursive: true });
    return d;
  };
  const dirs = { userData, dataDir: mk('data'), backupDir: mk('backups'), logDir: mk('logs') };
  const mgr = new SidecarManager({
    isPackaged: over.isPackaged ?? true,
    resourcesPath: userData,
    repoRoot: userData,
    appVersion: '2.0.0',
    dirs,
    secretKey: 'c'.repeat(48),
    logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
    backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
    platform: 'win32',
    envSource: {},
    existsSyncFn: () => false,
  });
  return { mgr, dirs, userData, mk };
}

describe('SidecarManager.setDirs and upgradeNow', () => {
  it('setDirs changes the folders the next engine start uses', () => {
    const { mgr, userData } = sidecar();
    const before = mgr.buildEnv(DEFAULT_CONFIG);
    const other = path.join(userData, 'elsewhere');
    mgr.setDirs({ userData: other, dataDir: path.join(other, 'data'), backupDir: path.join(other, 'bk'), logDir: path.join(other, 'logs') });
    const after = mgr.buildEnv(DEFAULT_CONFIG);
    expect(JSON.stringify(after)).toContain(path.join(other, 'data').replace(/\\/g, '\\\\'));
    expect(JSON.stringify(before)).not.toContain('elsewhere');
  });
  it('a LAN terminal cannot upgrade a database: the server owns it', async () => {
    const { mgr } = sidecar();
    expect(await mgr.upgradeNow({ ...DEFAULT_CONFIG, mode: 'lan' })).toEqual({
      ok: false,
      error: 'This PC is a LAN terminal: the server owns the database.',
    });
  });
  it('an install without its engine says so, touches no data and reports the failure on the status', async () => {
    const { mgr } = sidecar({ isPackaged: true });
    const r = await mgr.upgradeNow({ ...DEFAULT_CONFIG, mode: 'local' });
    expect(r.ok).toBe(false);
    expect(r.error).toContain('This installation is incomplete');
    expect(r.error).toContain('Your data was not opened or changed.');
    expect(mgr.getStatus().state).toBe('error');
  });
});

describe('DesktopUpdater.clearCache and the default JSON fetch', () => {
  async function feed(version: string) {
    let hits = 0;
    let current = version;
    const server = http.createServer((_req, res) => {
      hits += 1;
      res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ version: current, notes: 'n' }));
    });
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    const url = `http://127.0.0.1:${(server.address() as { port: number }).port}/latest.json`;
    return { url, hits: () => hits, set: (v: string) => (current = v), close: () => server.close() };
  }
  it('reads a JSON feed over http, caches it, and clearCache forces a fresh read', async () => {
    const f = await feed('2.1.0');
    try {
      const u = new DesktopUpdater();
      const first = await u.checkForUpdates('2.0.0', f.url);
      expect(first).toMatchObject({ checked: true, latestVersion: '2.1.0', updateAvailable: true });
      f.set('2.2.0');
      expect((await u.checkForUpdates('2.0.0', f.url)).latestVersion).toBe('2.1.0'); // cached
      expect(f.hits()).toBe(1);
      u.clearCache();
      expect((await u.checkForUpdates('2.0.0', f.url)).latestVersion).toBe('2.2.0');
      expect(f.hits()).toBe(2);
    } finally {
      f.close();
    }
  });
  it('a feed that is not JSON gives a plain error, not a crash', async () => {
    const server = http.createServer((_q, res) => res.writeHead(200).end('<html>nope</html>'));
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    try {
      const url = `http://127.0.0.1:${(server.address() as { port: number }).port}/latest.json`;
      const r = await new DesktopUpdater().checkForUpdates('2.0.0', url);
      expect(r.updateAvailable).toBe(false);
      expect(r.checked).toBe(false);
      expect(r.error).toContain('valid JSON');
    } finally {
      server.close();
    }
  });
});
