import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { BACKUP_STATUS_FILE, BackupScheduler, NOTIFY_AFTER_FAILURES } from '../src/backup/scheduler';
import { loadSqlite } from '../src/backup/sqliteBackup';
import { DEFAULT_CONFIG } from '../src/config/store';
import { DesktopConfig } from '../src/shared/types';

const HOUR = 3_600_000;
const MIN = 60_000;

let root: string;
const dirsOf = (r: string) => ({ userData: r, dataDir: path.join(r, 'data'), backupDir: path.join(r, 'backups'), logDir: path.join(r, 'logs') });

beforeEach(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-sched-missed-'));
  fs.mkdirSync(path.join(root, 'data'), { recursive: true });
  const DB = loadSqlite();
  const db = new DB(path.join(root, 'data', 'pharmacore.db'));
  db.exec('CREATE TABLE users (id INTEGER); CREATE TABLE medicines (id INTEGER); INSERT INTO users VALUES (1); INSERT INTO medicines VALUES (1);');
  db.close();
});
afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

type Timer = { fn: () => void; ms: number; cleared: boolean; unref: () => void };

function harness(over: Partial<DesktopConfig> = {}, clock: { t: number } = { t: Date.UTC(2026, 11, 9, 8, 0, 0) }) {
  const cfg = { ...DEFAULT_CONFIG, autoBackupIntervalHours: 24, ...over };
  const problems: string[] = [];
  const timers: Timer[] = [];
  const failNext = { value: false };
  const sched = new BackupScheduler({
    getConfig: () => cfg,
    getDirs: () => dirsOf(root),
    getDefaultBackupDir: () => path.join(root, 'backups'),
    env: {},
    now: () => new Date(clock.t),
    onProblem: (m) => problems.push(m),
    verify: (f) => (failNext.value ? { ok: false, error: 'bad copy', tables: [], counts: {} } : { ok: fs.existsSync(f), tables: [], counts: {} }),
    setTimer: (fn, ms) => {
      const t: Timer = { fn, ms, cleared: false, unref: () => undefined };
      timers.push(t);
      return t;
    },
    clearTimer: (t) => {
      (t as Timer).cleared = true;
    },
  });
  return { sched, clock, problems, timers, failNext };
}

const dbFiles = () => fs.readdirSync(path.join(root, 'backups')).filter((f) => f.endsWith('.db'));
const ageNewest = (ms: number) => {
  for (const f of dbFiles()) {
    const p = path.join(root, 'backups', f);
    const when = new Date(Date.now() - ms);
    fs.utimesSync(p, when, when);
  }
};

describe('backup scheduler: timers', () => {
  it('start waits 90 seconds for the first check, stop cancels it', () => {
    const h = harness();
    h.sched.start();
    expect(h.timers).toHaveLength(1);
    expect(h.timers[0].ms).toBe(90_000);
    h.sched.stop();
    expect(h.timers[0].cleared).toBe(true);
    // a stopped scheduler does not schedule again
    h.sched.stop();
  });

  it('after the first check it runs again every 10 minutes', async () => {
    const h = harness();
    h.sched.start();
    h.timers[0].fn();
    await new Promise((r) => setTimeout(r, 200));
    expect(dbFiles()).toHaveLength(1); // nothing existed, so the first check made a backup
    expect(h.timers).toHaveLength(2);
    expect(h.timers[1].ms).toBe(10 * MIN);
  });

  it('does not reschedule after stop even if a pass was running', async () => {
    const h = harness();
    h.sched.start();
    h.timers[0].fn();
    h.sched.stop();
    await new Promise((r) => setTimeout(r, 200));
    expect(h.timers).toHaveLength(1);
  });
});

describe('backup scheduler: a missed run', () => {
  it('a backup 3 days old with a 24 hour interval is due, the next one is not', async () => {
    const h = harness();
    await h.sched.runNow('manual');
    ageNewest(3 * 24 * HOUR);
    const before = h.sched.getStatus();
    expect(new Date(before.nextDueAt as string).getTime()).toBeLessThan(Date.now() - 24 * HOUR);

    h.clock.t = Date.now(); // the till was off; it is now back on
    const r = await h.sched.tick();
    expect(r.ok).toBe(true);
    expect(r.skipped).toBeUndefined();
    expect(r.file).toBeDefined();
    h.clock.t += 5_000; // file times are real, the clock here is fake: move past the write
    expect((await h.sched.tick()).skipped).toBe('not due');
  });

  it('exactly at the interval it is due, one minute before it is not', async () => {
    const h = harness();
    await h.sched.runNow('manual');
    const file = path.join(root, 'backups', dbFiles()[0]);
    const base = Date.now() - 24 * HOUR;
    fs.utimesSync(file, new Date(base + MIN), new Date(base + MIN));
    h.clock.t = Date.now();
    expect((await h.sched.tick()).skipped).toBe('not due');
    fs.utimesSync(file, new Date(base), new Date(base));
    h.clock.t = Date.now() + 1;
    expect((await h.sched.tick()).skipped).toBeUndefined();
  });

  it('after a restart the new scheduler reads the saved status and catches up', async () => {
    const first = harness();
    await first.sched.runNow('manual');
    const saved = first.sched.getStatus();
    ageNewest(2 * 24 * HOUR);

    const second = harness(); // a fresh process: no memory except backup-status.json
    const st = second.sched.getStatus();
    expect(st.lastFile).toBe(saved.lastFile);
    expect(st.lastSuccessAt).toBe(saved.lastSuccessAt);
    second.clock.t = Date.now();
    const r = await second.sched.tick();
    expect(r.ok).toBe(true);
    expect(r.file).toBeDefined();
    expect(second.sched.getStatus().lastSuccessAt).not.toBe(saved.lastSuccessAt);
  });
});

describe('backup scheduler: failures across a restart', () => {
  it('waits 15 minutes before retrying a failed run, even after a restart', async () => {
    const h = harness();
    h.failNext.value = true;
    expect((await h.sched.runNow('schedule')).ok).toBe(false);
    expect(h.sched.getStatus().consecutiveFailures).toBe(1);

    const restarted = harness({}, h.clock);
    expect(restarted.sched.getStatus().consecutiveFailures).toBe(1);
    expect((await restarted.sched.tick()).skipped).toBe('waiting to retry after a failure');
    restarted.clock.t += 14 * MIN;
    expect((await restarted.sched.tick()).skipped).toBe('waiting to retry after a failure');
    restarted.clock.t += 2 * MIN; // 16 minutes after the failed attempt
    const retry = await restarted.sched.tick();
    expect(retry.skipped).toBeUndefined();
    expect(retry.ok).toBe(true);
    expect(restarted.sched.getStatus().consecutiveFailures).toBe(0);
    expect(restarted.sched.getStatus().lastError).toBeUndefined();
  });

  it('tells the counter on the second failure in a row, once, and a restart does not reset the count', async () => {
    const h = harness();
    h.failNext.value = true;
    await h.sched.runNow('schedule');
    expect(h.problems).toEqual([]);

    const restarted = harness({}, h.clock);
    restarted.failNext.value = true;
    await restarted.sched.runNow('schedule');
    expect(restarted.sched.getStatus().consecutiveFailures).toBe(NOTIFY_AFTER_FAILURES);
    expect(restarted.problems).toHaveLength(1);
    expect(restarted.problems[0]).toContain('failed 2 times in a row');
    await restarted.sched.runNow('schedule');
    expect(restarted.problems).toHaveLength(1); // third failure does not repeat the notice
  });

  it('a corrupt status file starts clean instead of blocking backups', async () => {
    fs.writeFileSync(path.join(root, BACKUP_STATUS_FILE), '{not json');
    const h = harness();
    expect(h.sched.getStatus().consecutiveFailures).toBe(0);
    expect((await h.sched.tick()).ok).toBe(true);
  });

  it('refuses a second run while one is in progress (re-entered from inside the snapshot)', async () => {
    const cfg = { ...DEFAULT_CONFIG };
    let inner: unknown;
    const sched: BackupScheduler = new BackupScheduler({
      getConfig: () => cfg,
      getDirs: () => dirsOf(root),
      getDefaultBackupDir: () => path.join(root, 'backups'),
      env: {},
      snapshot: () => {
        void sched.runNow('manual').then((r) => (inner = r));
        return { ok: false, error: 'stop here' };
      },
    });
    await sched.runNow('manual');
    await new Promise((r) => setTimeout(r, 20));
    expect(inner).toEqual({ ok: false, error: 'A backup is already running.' });
    expect(sched.getStatus().running).toBe(false);
  });
});
