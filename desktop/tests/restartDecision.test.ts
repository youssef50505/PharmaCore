import { describe, expect, it } from 'vitest';
import { restartForConfigChange } from '../src/ipc/restart';
import { DEFAULT_CONFIG, normalizeConfig } from '../src/config/store';
import type { DesktopConfig } from '../src/shared/types';

const base: DesktopConfig = normalizeConfig(DEFAULT_CONFIG);

function changed(patch: Partial<DesktopConfig>): DesktopConfig {
  return { ...base, ...patch };
}

describe('which settings save restarts the bundled engine', () => {
  it('does not restart for a setting the engine never reads', () => {
    expect(restartForConfigChange(base, changed({ paperWidthMm: 58 }))).toBe('none');
    expect(restartForConfigChange(base, changed({ printerName: 'Epson TM-T20III' }))).toBe('none');
    expect(restartForConfigChange(base, changed({ silentPrint: true }))).toBe('none');
    expect(restartForConfigChange(base, changed({ autoOpenCashDrawer: true }))).toBe('none');
  });

  it('restarts for the settings the engine reads when it starts', () => {
    expect(restartForConfigChange(base, changed({ localPort: 18421 }))).toBe('local');
    expect(restartForConfigChange(base, changed({ databaseUrl: 'postgresql://pc@db/pharmacore' }))).toBe('local');
  });

  // The backup folder is in this list on purpose. The engine reads PHARMACORE_BACKUP_DIR once at start
  // (backend/app/core/database.py) and its scheduled backup, restore list and first-run upload all use
  // that value. Without a restart the engine keeps writing automatic backups into the old folder, where
  // the panel's list of the new folder never shows them: two backup folders, one of them invisible.
  // If this expectation is dropped to save the restart, the engine's backup dir has to move with it.
  it('restarts when only the backup folder changes, so the engine does not keep writing to the old one', () => {
    const next = changed({ backupDir: '/mnt/backup-drive/pharmacore' });
    expect(next.backupDir).not.toBe(base.backupDir);
    expect(restartForConfigChange(base, next)).toBe('local');
  });

  it('restarts when the mode or the LAN server changes', () => {
    expect(restartForConfigChange(base, changed({ mode: 'lan', lanServerUrl: 'http://192.168.1.55:8000' }))).toBe('lan');
    const lan = changed({ mode: 'lan', lanServerUrl: 'http://192.168.1.55:8000' });
    expect(restartForConfigChange(lan, { ...lan, lanServerUrl: 'http://192.168.1.60:8000' })).toBe('lan');
    expect(restartForConfigChange(lan, { ...lan, lanServerUrl: 'http://192.168.1.60:8000', paperWidthMm: 58 })).toBe('lan');
    expect(restartForConfigChange(lan, lan)).toBe('none');
  });

  it('leaves a LAN setting alone while the app is local', () => {
    // lanServerUrl is stored but nothing reads it in local mode, so saving it must not bounce the engine.
    expect(restartForConfigChange(base, changed({ lanServerUrl: 'http://192.168.1.55:8000' }))).toBe('none');
  });
});
