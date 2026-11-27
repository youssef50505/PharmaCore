import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { exportBackupToDisk, listLocalBackups } from '../src/backup/localBackup';
import { ConfigStore, DEFAULT_CONFIG, getActiveApiTarget, normalizeConfig } from '../src/config/store';
import { compareSemver, DesktopUpdater } from '../src/updater/autoUpdater';

const tempDirs: string[] = [];

function makeTempDir(prefix: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop()!;
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe('ConfigStore & normalization', () => {
  it('exposes safe defaults including autoOpenCashDrawer=false and updateFeedUrl=""', () => {
    expect(DEFAULT_CONFIG.autoOpenCashDrawer).toBe(false);
    expect(DEFAULT_CONFIG.updateFeedUrl).toBe('');
    expect(DEFAULT_CONFIG.paperWidthMm).toBe(80);
    expect(DEFAULT_CONFIG.mode).toBe('local');
  });

  it('deserializes legacy partial config files without new keys safely', () => {
    const dir = makeTempDir('pharmacore-cfg-');
    const store = new ConfigStore(dir);
    fs.writeFileSync(
      store.getConfigPath(),
      JSON.stringify({
        mode: 'lan',
        lanServerUrl: 'http://192.168.1.55:8000///',
        localPort: 80, // invalid privileged port -> fallback
        paperWidthMm: 58,
      }),
      'utf-8'
    );

    const cfg = store.loadConfig();
    expect(cfg.mode).toBe('lan');
    expect(cfg.lanServerUrl).toBe('http://192.168.1.55:8000');
    expect(cfg.localPort).toBe(DEFAULT_CONFIG.localPort);
    expect(cfg.paperWidthMm).toBe(58);
    expect(cfg.autoOpenCashDrawer).toBe(false);
    expect(cfg.updateFeedUrl).toBe('');
    expect(getActiveApiTarget(cfg)).toBe('http://192.168.1.55:8000');
  });

  it('writes desktop-config.json atomically without leaving .tmp files behind', () => {
    const dir = makeTempDir('pharmacore-atomic-');
    const store = new ConfigStore(dir);

    const saved = store.saveConfig({
      printerName: 'XP-80C Thermal',
      silentPrint: true,
      autoOpenCashDrawer: true,
      paperWidthMm: 58,
      updateFeedUrl: 'https://updates.pharmacore.local/latest.json',
    });

    expect(saved.printerName).toBe('XP-80C Thermal');
    expect(saved.autoOpenCashDrawer).toBe(true);

    const files = fs.readdirSync(dir);
    expect(files.filter((f) => f.endsWith('.tmp'))).toHaveLength(0);
    expect(store.loadConfig()).toEqual(saved);
  });

  it('persists window bounds and ensures persistent secret key >= 32 chars', () => {
    const dir = makeTempDir('pharmacore-bounds-');
    const store = new ConfigStore(dir);

    const bounds = store.saveWindowBounds({ x: 120, y: 80, width: 1280, height: 760, isMaximized: true });
    expect(store.loadWindowBounds()).toEqual(bounds);

    const key1 = store.ensureSecretKey();
    const key2 = store.ensureSecretKey();
    expect(key1.length).toBeGreaterThanOrEqual(32);
    expect(key2).toBe(key1);
  });

  it('normalizes arbitrary untrusted input cleanly', () => {
    const normalized = normalizeConfig({
      mode: 'unknown' as 'local',
      paperWidthMm: 72 as 80,
      localPort: 999999,
      lanServerUrl: '   ',
    });
    expect(normalized.mode).toBe('local');
    expect(normalized.paperWidthMm).toBe(80);
    expect(normalized.localPort).toBe(18420);
    expect(normalized.lanServerUrl).toBe(DEFAULT_CONFIG.lanServerUrl);
  });
});

describe('Local backup manager', () => {
  it('lists backups newest-first and exports selected backup via save dialog', async () => {
    const dir = makeTempDir('pharmacore-backups-');
    const backupDir = path.join(dir, 'backups');
    const usbDir = path.join(dir, 'usb');
    fs.mkdirSync(backupDir, { recursive: true });

    const oldFile = path.join(backupDir, 'backup-old.db');
    const newFile = path.join(backupDir, 'backup-new.db');
    fs.writeFileSync(oldFile, 'old-data');
    fs.utimesSync(oldFile, new Date('2025-01-01T00:00:00Z'), new Date('2025-01-01T00:00:00Z'));
    fs.writeFileSync(newFile, 'new-backup-payload');
    fs.writeFileSync(path.join(backupDir, 'ignore.tmp'), 'temp');

    const entries = listLocalBackups(backupDir);
    expect(entries.map((e) => e.name)).toEqual(['backup-new.db', 'backup-old.db']);

    const destPath = path.join(usbDir, 'exported.db');
    const res = await exportBackupToDisk({
      backupDir,
      showSaveDialogFn: async () => ({ canceled: false, filePath: destPath }),
    });
    expect(res).toEqual({ ok: true, savedTo: destPath });
    expect(fs.readFileSync(destPath, 'utf-8')).toBe('new-backup-payload');

    const blocked = await exportBackupToDisk({
      backupDir,
      filename: '../escape.db',
      showSaveDialogFn: async () => ({ canceled: false, filePath: destPath }),
    });
    expect(blocked.ok).toBe(false);
  });
});

describe('DesktopUpdater', () => {
  it('compares semver correctly and handles GitHub release feeds and offline errors', async () => {
    expect(compareSemver('2.1.0', '2.0.9')).toBe(1);
    expect(compareSemver('v2.0.0', '2.0.0')).toBe(0);
    expect(compareSemver('1.9.5', '2.0.0')).toBe(-1);

    const updater = new DesktopUpdater({
      fetchJsonFn: async () => ({
        tag_name: 'v2.2.0',
        html_url: 'https://github.com/pharmacore/erp/releases/tag/v2.2.0',
        body: 'Thermal speed improvements',
      }),
    });

    const offlineDefault = await updater.checkForUpdates('2.0.0', '');
    expect(offlineDefault.checked).toBe(true);
    expect(offlineDefault.updateAvailable).toBe(false);

    const available = await updater.checkForUpdates('2.0.0', 'https://api.github.com/repos/x/y/releases/latest');
    expect(available.checked).toBe(true);
    expect(available.updateAvailable).toBe(true);
    expect(available.latestVersion).toBe('2.2.0');

    const failingUpdater = new DesktopUpdater({
      fetchJsonFn: async () => {
        throw new Error('ENOTFOUND offline');
      },
    });
    const failed = await failingUpdater.checkForUpdates('2.0.0', 'https://offline.invalid/latest.json');
    expect(failed.checked).toBe(false);
    expect(failed.updateAvailable).toBe(false);
    expect(failed.error).toContain('ENOTFOUND');
  });
});
