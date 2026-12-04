import fs from 'node:fs';
import path from 'node:path';
import { atomicWriteJson } from '../config/store';
import { resolveSqliteFilePath } from '../sidecar/manager';
import { DesktopBackupRunResult, DesktopBackupStatus, DesktopConfig, UserDataDirs } from '../shared/types';
import {
  createSqliteSnapshot,
  listRoutineBackups,
  pruneRoutineBackups,
  restoreTest,
  SnapshotResult,
  VerifyResult,
} from './sqliteBackup';

export const BACKUP_STATUS_FILE = 'backup-status.json';

const FIRST_CHECK_DELAY_MS = 90_000;
const TICK_MS = 10 * 60_000;
const RETRY_AFTER_FAILURE_MS = 15 * 60_000;
const EXIT_BACKUP_MIN_AGE_MS = 30 * 60_000;
/** A failure on this many runs in a row is reported to the person at the counter. */
export const NOTIFY_AFTER_FAILURES = 2;

interface PersistedState {
  lastAttemptAt?: string;
  lastSuccessAt?: string;
  lastFile?: string;
  lastSizeBytes?: number;
  lastVerifiedAt?: string;
  lastVerifiedFile?: string;
  lastError?: string;
  consecutiveFailures: number;
}

export interface BackupSchedulerDeps {
  getConfig: () => DesktopConfig;
  getDirs: () => UserDataDirs;
  getDefaultBackupDir: () => string;
  /** Statuses of the engine PC: `local` mode only has a database file to back up. */
  now?: () => Date;
  snapshot?: (sourceDb: string, backupDir: string, now: Date) => SnapshotResult;
  verify?: (file: string) => VerifyResult;
  env?: NodeJS.ProcessEnv;
  log?: { info: (m: string) => void; warn: (m: string) => void; error: (m: string) => void };
  /** Called when automatic backups fail repeatedly or have not succeeded for too long. */
  onProblem?: (message: string) => void;
  setTimer?: (fn: () => void, ms: number) => { unref?: () => void } & object;
  clearTimer?: (timer: object) => void;
}

/** True when a new backup should be made: automatic backups are on and the newest one is older than the interval. */
export function isBackupDue(newestMtimeMs: number | null, intervalHours: number, nowMs: number): boolean {
  if (newestMtimeMs === null) return true;
  // A backup dated after "now" means the clock was set back (a dead CMOS battery after a power cut, or someone
  // correcting the date). Without this the machine would count that file as newer than now for days and quietly
  // stop taking backups until the clock caught up again.
  if (newestMtimeMs > nowMs) return true;
  return nowMs - newestMtimeMs >= intervalHours * 3_600_000;
}

/**
 * Makes a verified local backup on a schedule, prunes old ones, and keeps a small status file the settings screen
 * and the tray can read. It works on the SQLite file directly, so it keeps working when the engine does not.
 */
export class BackupScheduler {
  private timer: (object & { unref?: () => void }) | null = null;
  private running = false;
  private stopped = true;
  private staleNotified = false;
  private state: PersistedState = { consecutiveFailures: 0 };
  private readonly statePath: string;
  private readonly now: () => Date;
  private readonly snapshot: NonNullable<BackupSchedulerDeps['snapshot']>;
  private readonly verify: NonNullable<BackupSchedulerDeps['verify']>;
  private readonly env: NodeJS.ProcessEnv;

  constructor(private readonly deps: BackupSchedulerDeps) {
    this.now = deps.now ?? (() => new Date());
    this.snapshot = deps.snapshot ?? createSqliteSnapshot;
    this.verify = deps.verify ?? restoreTest;
    this.env = deps.env ?? process.env;
    this.statePath = path.join(this.deps.getDirs().userData, BACKUP_STATUS_FILE);
    this.state = this.loadState();
  }

  private loadState(): PersistedState {
    try {
      const raw = JSON.parse(fs.readFileSync(this.statePath, 'utf-8')) as Partial<PersistedState>;
      return {
        lastAttemptAt: typeof raw.lastAttemptAt === 'string' ? raw.lastAttemptAt : undefined,
        lastSuccessAt: typeof raw.lastSuccessAt === 'string' ? raw.lastSuccessAt : undefined,
        lastFile: typeof raw.lastFile === 'string' ? raw.lastFile : undefined,
        lastSizeBytes: typeof raw.lastSizeBytes === 'number' ? raw.lastSizeBytes : undefined,
        lastVerifiedAt: typeof raw.lastVerifiedAt === 'string' ? raw.lastVerifiedAt : undefined,
        lastVerifiedFile: typeof raw.lastVerifiedFile === 'string' ? raw.lastVerifiedFile : undefined,
        lastError: typeof raw.lastError === 'string' ? raw.lastError : undefined,
        consecutiveFailures: Number.isInteger(raw.consecutiveFailures) ? Number(raw.consecutiveFailures) : 0,
      };
    } catch {
      return { consecutiveFailures: 0 };
    }
  }

  private saveState(): void {
    try {
      atomicWriteJson(this.statePath, this.state);
    } catch (err) {
      this.deps.log?.warn(`Could not save backup status: ${(err as Error).message}`);
    }
  }

  /** Why no desktop backup applies right now, or null when one can be made. */
  private inapplicable(cfg: DesktopConfig): { mode: 'off' | 'engine' | 'not_applicable'; note: string } | null {
    if (cfg.mode === 'lan') return { mode: 'not_applicable', note: 'This PC is a terminal. The server PC makes the backups.' };
    if (resolveSqliteFilePath(cfg.databaseUrl, this.deps.getDirs().dataDir) === null) {
      return { mode: 'not_applicable', note: 'The database is PostgreSQL. Back it up on the database server (pg_dump).' };
    }
    if ((this.env.PHARMACORE_BACKUP_KEY ?? '').trim() !== '') {
      return { mode: 'engine', note: 'Backups are encrypted by the engine (PHARMACORE_BACKUP_KEY is set).' };
    }
    if (!cfg.autoBackupEnabled) return { mode: 'off', note: 'Automatic backups are turned off.' };
    return null;
  }

  /** The newest backup whose timestamp is not in the future; a file dated ahead of the clock is ignored for
   *  scheduling, so a clock that was ahead once cannot make every later tick look overdue. */
  private newestUsable(nowMs: number) {
    return listRoutineBackups(this.deps.getDirs().backupDir).find((f) => f.mtimeMs <= nowMs) ?? null;
  }

  getStatus(): DesktopBackupStatus {
    const cfg = this.deps.getConfig();
    const dirs = this.deps.getDirs();
    const skip = this.inapplicable(cfg);
    const newest = this.newestUsable(this.now().getTime());
    let nextDueAt: string | undefined;
    if (!skip) {
      const base = newest ? newest.mtimeMs + cfg.autoBackupIntervalHours * 3_600_000 : this.now().getTime();
      nextDueAt = new Date(base).toISOString();
    }
    return {
      mode: skip ? skip.mode : 'on',
      note: skip?.note,
      backupDir: dirs.backupDir,
      folderFallback: cfg.backupDir !== '' && path.resolve(cfg.backupDir) !== path.resolve(dirs.backupDir),
      intervalHours: cfg.autoBackupIntervalHours,
      keep: cfg.autoBackupKeep,
      ...this.state,
      nextDueAt,
      running: this.running,
    };
  }

  start(): void {
    this.stopped = false;
    this.schedule(FIRST_CHECK_DELAY_MS);
  }

  stop(): void {
    this.stopped = true;
    if (this.timer) {
      (this.deps.clearTimer ?? ((t) => clearTimeout(t as NodeJS.Timeout)))(this.timer);
      this.timer = null;
    }
  }

  private schedule(ms: number): void {
    if (this.stopped) return;
    const set = this.deps.setTimer ?? ((fn, delay) => setTimeout(fn, delay));
    this.timer = set(() => {
      this.timer = null;
      void this.tick().finally(() => this.schedule(TICK_MS));
    }, ms);
    this.timer.unref?.();
  }

  /** One scheduler pass: back up when due. Safe to call at any time. */
  async tick(): Promise<DesktopBackupRunResult> {
    const cfg = this.deps.getConfig();
    if (this.inapplicable(cfg)) return { ok: true, skipped: 'not applicable' };
    const dirs = this.deps.getDirs();
    const nowMs = this.now().getTime();
    const newest = this.newestUsable(nowMs);
    if (!isBackupDue(newest?.mtimeMs ?? null, cfg.autoBackupIntervalHours, nowMs)) {
      this.checkStale(cfg, nowMs);
      return { ok: true, skipped: 'not due' };
    }
    const lastAttempt = this.state.lastAttemptAt ? Date.parse(this.state.lastAttemptAt) : 0;
    if (this.state.consecutiveFailures > 0 && nowMs - lastAttempt < RETRY_AFTER_FAILURE_MS) {
      return { ok: true, skipped: 'waiting to retry after a failure' };
    }
    return this.runNow('schedule');
  }

  /** The backup that runs when the app closes, after the engine has stopped. Skipped when a recent one exists. */
  async runOnExit(): Promise<DesktopBackupRunResult> {
    const cfg = this.deps.getConfig();
    if (!cfg.backupOnExit || this.inapplicable(cfg)) return { ok: true, skipped: 'not applicable' };
    const nowMs = this.now().getTime();
    const newest = this.newestUsable(nowMs);
    if (newest && nowMs - newest.mtimeMs < EXIT_BACKUP_MIN_AGE_MS) return { ok: true, skipped: 'recent backup exists' };
    return this.runNow('exit');
  }

  /** Backs up now (also the "Back up now" button). Verifies the result with a restore test before keeping it. */
  async runNow(reason: 'manual' | 'schedule' | 'exit'): Promise<DesktopBackupRunResult> {
    if (this.running) return { ok: false, error: 'A backup is already running.' };
    const cfg = this.deps.getConfig();
    const skip = this.inapplicable(cfg);
    // A manual request works even when automatic backups are switched off; it cannot work without a SQLite file.
    if (skip && !(reason === 'manual' && skip.mode === 'off')) return { ok: false, skipped: skip.note, error: skip.note };
    const dirs = this.deps.getDirs();
    const source = resolveSqliteFilePath(cfg.databaseUrl, dirs.dataDir);
    if (!source) return { ok: false, error: 'No SQLite database to back up.' };

    this.running = true;
    const startedAt = this.now();
    this.state.lastAttemptAt = startedAt.toISOString();
    try {
      const snap = this.snapshot(source, dirs.backupDir, startedAt);
      if (!snap.ok || !snap.file) return this.fail(snap.error ?? 'the snapshot could not be made');

      const file = path.join(dirs.backupDir, snap.file);
      const check = this.verify(file);
      if (!check.ok) {
        try {
          fs.rmSync(file, { force: true });
        } catch {
          // keep going: the failure is what matters
        }
        return this.fail(`the backup failed its restore test and was discarded: ${check.error}`);
      }

      const pruned = pruneRoutineBackups(dirs.backupDir, cfg.autoBackupKeep, new Set([snap.file]));
      this.state = {
        ...this.state,
        lastSuccessAt: this.now().toISOString(),
        lastFile: snap.file,
        lastSizeBytes: snap.sizeBytes,
        lastVerifiedAt: this.now().toISOString(),
        lastVerifiedFile: snap.file,
        lastError: undefined,
        consecutiveFailures: 0,
      };
      this.staleNotified = false;
      this.saveState();
      this.deps.log?.info(`Backup ${snap.file} written and verified (${reason})${pruned.length ? `; removed ${pruned.length} old` : ''}`);
      return { ok: true, file: snap.file, sizeBytes: snap.sizeBytes, verified: true, pruned };
    } catch (err) {
      return this.fail((err as Error).message);
    } finally {
      this.running = false;
    }
  }

  private fail(error: string): DesktopBackupRunResult {
    this.state.lastError = error;
    this.state.consecutiveFailures += 1;
    this.saveState();
    this.deps.log?.error(`Backup failed: ${error}`);
    if (this.state.consecutiveFailures === NOTIFY_AFTER_FAILURES) {
      this.deps.onProblem?.(`Automatic backup failed ${NOTIFY_AFTER_FAILURES} times in a row: ${error}`);
    }
    return { ok: false, error };
  }

  /** A pharmacy must not discover on the day of a disk failure that the last good backup is a month old. */
  private checkStale(cfg: DesktopConfig, nowMs: number): void {
    const last = this.state.lastSuccessAt ? Date.parse(this.state.lastSuccessAt) : null;
    const newest = this.newestUsable(nowMs);
    const latest = Math.max(last && last <= nowMs ? last : 0, newest?.mtimeMs ?? 0);
    if (latest > 0 && nowMs - latest > cfg.autoBackupIntervalHours * 3_600_000 * 3 && this.state.consecutiveFailures === 0 && !this.staleNotified) {
      this.staleNotified = true;
      this.deps.onProblem?.('No backup has been made for a long time. Open Settings and check the backup folder.');
    }
  }
}
