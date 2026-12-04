import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { BackupScheduler, isBackupDue } from '../src/backup/scheduler';
import { loadSqlite } from '../src/backup/sqliteBackup';
import { DEFAULT_CONFIG } from '../src/config/store';
import { DesktopConfig } from '../src/shared/types';

let root: string;
const dirsOf = (r: string) => ({ userData: r, dataDir: path.join(r, 'data'), backupDir: path.join(r, 'backups'), logDir: path.join(r, 'logs') });

beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-sched-'));
  fs.mkdirSync(path.join(root, 'data'), { recursive: true });
  const DB = loadSqlite();
  const db = new DB(path.join(root, 'data', 'pharmacore.db'));
  db.exec("CREATE TABLE users (id INTEGER); CREATE TABLE medicines (id INTEGER); INSERT INTO users VALUES (1); INSERT INTO medicines VALUES (1);");
  db.close();
});
afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

function make(over: Partial<DesktopConfig> = {}, extra: Partial<ConstructorParameters<typeof BackupScheduler>[0]> = {}, problems: string[] = []) {
  const cfg = { ...DEFAULT_CONFIG, ...over };
  return new BackupScheduler({
    getConfig: () => cfg,
    getDirs: () => dirsOf(root),
    getDefaultBackupDir: () => path.join(root, 'backups'),
    env: {},
    onProblem: (m) => problems.push(m),
    ...extra,
  });
}

describe('isBackupDue', () => {
  it('is due with no backup, or an old one', () => {
    expect(isBackupDue(null, 12, 0)).toBe(true);
    expect(isBackupDue(0, 12, 11 * 3_600_000)).toBe(false);
    expect(isBackupDue(0, 12, 12 * 3_600_000)).toBe(true);
  });

  it('is due when the newest backup is dated in the future, so a reset clock does not stop backups', () => {
    const now = 1_800_000_000_000;
    // a till whose clock jumped back (dead CMOS battery after a power cut) sees its own backups as "later than now"
    expect(isBackupDue(now + 5 * 86_400_000, 12, now)).toBe(true);
  });
});

describe('BackupScheduler', () => {
  it('does not make a backup on every tick just because one file carries a future date', async () => {
    const backups = path.join(root, 'backups');
    fs.mkdirSync(backups, { recursive: true });
    const future = path.join(backups, 'pharmacore_backup_20350101_000000.db');
    fs.writeFileSync(future, '');
    const ahead = new Date(Date.now() + 9 * 365 * 86_400_000);
    fs.utimesSync(future, ahead, ahead);

    const s = make();
    const first = await s.runNow('manual');
    expect(first.ok).toBe(true);
    const second = await s.tick();
    expect(second.skipped).toBe('not due');
  });

  it('backs up, verifies by restore test and records the status', async () => {
    const s = make();
    const r = await s.runNow('manual');
    expect(r.ok).toBe(true);
    expect(r.verified).toBe(true);
    const st = s.getStatus();
    expect(st.mode).toBe('on');
    expect(st.lastFile).toBe(r.file);
    expect(st.consecutiveFailures).toBe(0);
    expect(fs.existsSync(path.join(root, 'backup-status.json'))).toBe(true);
  });
  it('does not repeat a backup that is not due', async () => {
    const s = make();
    await s.runNow('manual');
    expect((await s.tick()).skipped).toBe('not due');
  });
  it('prunes to the configured number of copies', async () => {
    let n = 0;
    const s = make({ autoBackupKeep: 3 }, { now: () => new Date(Date.UTC(2026, 10, 1, 0, 0, n++ * 60)) });
    for (let i = 0; i < 5; i++) await s.runNow('manual');
    expect(fs.readdirSync(path.join(root, 'backups')).filter((f) => f.endsWith('.db'))).toHaveLength(3);
  });
  it('is not applicable for a LAN terminal, PostgreSQL or engine-encrypted backups', async () => {
    expect(make({ mode: 'lan' }).getStatus().mode).toBe('not_applicable');
    expect(make({ databaseUrl: 'postgresql://u:p@h/db' }).getStatus().mode).toBe('not_applicable');
    const enc = make({}, { env: { PHARMACORE_BACKUP_KEY: 'k' } });
    expect(enc.getStatus().mode).toBe('engine');
    expect((await enc.tick()).skipped).toBeDefined();
  });
  it('is off when disabled but still allows a manual backup', async () => {
    const s = make({ autoBackupEnabled: false });
    expect(s.getStatus().mode).toBe('off');
    expect((await s.tick()).skipped).toBeDefined();
    expect((await s.runNow('manual')).ok).toBe(true);
  });
  it('discards a backup that fails its restore test and reports repeated failures', async () => {
    const problems: string[] = [];
    const s = make({}, { verify: () => ({ ok: false, error: 'bad', tables: [], counts: {} }) }, problems);
    expect((await s.runNow('manual')).ok).toBe(false);
    expect(fs.readdirSync(path.join(root, 'backups')).filter((f) => f.endsWith('.db'))).toHaveLength(0);
    await s.runNow('manual');
    expect(s.getStatus().consecutiveFailures).toBe(2);
    expect(problems.length).toBeGreaterThanOrEqual(1);
  });
  it('makes an exit backup only when the last one is old', async () => {
    const s = make();
    expect((await s.runOnExit()).ok).toBe(true);
    expect((await s.runOnExit()).skipped).toBeDefined();
  });
});
