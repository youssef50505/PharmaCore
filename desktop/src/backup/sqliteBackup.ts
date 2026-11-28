import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { DatabaseSync as DatabaseSyncType } from 'node:sqlite';

/**
 * Local SQLite backups made by the desktop shell itself, so a copy exists even when the engine is broken.
 *
 * A snapshot is made with `VACUUM INTO`, which gives a complete, consistent copy while the engine keeps writing
 * (WAL mode), unlike copying the .db file, which can miss pages that still sit in the -wal file. The snapshot is
 * written to a side file, checked, and only then renamed to its final name, so a half-written or damaged file never
 * looks like a backup.
 *
 * File names match the engine's own (`pharmacore_backup_<time>.db`), so the engine's backup list and restore
 * screen see them too.
 */

export const BACKUP_PREFIX = 'pharmacore_backup_';
export const CORE_TABLES = ['users', 'medicines'] as const;
const SQLITE_MAGIC = Buffer.from('SQLite format 3\0', 'latin1');

type DatabaseCtor = new (path: string, options?: { readOnly?: boolean; timeout?: number }) => DatabaseSyncType;

/** `node:sqlite` ships with Electron 35 (Node 22.16). It is loaded lazily so a runtime without it fails only here. */
export function loadSqlite(): DatabaseCtor {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const mod = require('node:sqlite') as { DatabaseSync: DatabaseCtor };
  return mod.DatabaseSync;
}

export interface BackupFileName {
  name: string;
  mtimeMs: number;
  sizeBytes: number;
}

/** Same shape as the engine's `%Y%m%d_%H%M%S_%f` stamp. */
export function backupStamp(now: Date): string {
  const p = (n: number, w = 2): string => String(n).padStart(w, '0');
  return (
    `${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}_` +
    `${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}_${p(now.getMilliseconds(), 3)}000`
  );
}

export function isRoutineBackupName(name: string): boolean {
  return (
    name.startsWith(BACKUP_PREFIX) &&
    !name.endsWith('.partial') &&
    !name.endsWith('.tmp') &&
    /\.(db|dump)(\.enc)?$/.test(name)
  );
}

export function listRoutineBackups(dir: string): BackupFileName[] {
  let names: string[];
  try {
    names = fs.readdirSync(dir);
  } catch {
    return [];
  }
  const out: BackupFileName[] = [];
  for (const name of names) {
    if (!isRoutineBackupName(name)) continue;
    try {
      const stat = fs.statSync(path.join(dir, name));
      if (stat.isFile()) out.push({ name, mtimeMs: stat.mtimeMs, sizeBytes: stat.size });
    } catch {
      // vanished while listing
    }
  }
  return out.sort((a, b) => b.mtimeMs - a.mtimeMs || b.name.localeCompare(a.name));
}

export interface VerifyResult {
  ok: boolean;
  error?: string;
  tables: string[];
  counts: Record<string, number>;
}

/** Opens a SQLite file read-only and checks it the way a restore would rely on it. */
export function verifySqliteFile(file: string): VerifyResult {
  const empty: VerifyResult = { ok: false, tables: [], counts: {} };
  let header: Buffer;
  try {
    const fd = fs.openSync(file, 'r');
    try {
      header = Buffer.alloc(16);
      fs.readSync(fd, header, 0, 16, 0);
    } finally {
      fs.closeSync(fd);
    }
  } catch (err) {
    return { ...empty, error: `cannot read the file: ${(err as Error).message}` };
  }
  if (!header.equals(SQLITE_MAGIC)) return { ...empty, error: 'not a SQLite database file' };

  let db: DatabaseSyncType | null = null;
  try {
    const Database = loadSqlite();
    db = new Database(file, { readOnly: true, timeout: 10_000 });
    const integrity = db.prepare('PRAGMA integrity_check').all() as Array<Record<string, unknown>>;
    const verdict = integrity.map((row) => String(Object.values(row)[0])).join('; ');
    if (verdict !== 'ok') return { ...empty, error: `integrity check failed: ${verdict.slice(0, 300)}` };
    const tables = (db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").all() as Array<{ name: string }>).map(
      (row) => row.name
    );
    for (const core of CORE_TABLES) {
      if (!tables.includes(core)) return { ...empty, tables, error: `the core table "${core}" is missing` };
    }
    const counts: Record<string, number> = {};
    for (const table of CORE_TABLES) {
      const row = db.prepare(`SELECT COUNT(*) AS n FROM "${table}"`).get() as { n: number | bigint };
      counts[table] = Number(row.n);
    }
    return { ok: true, tables, counts };
  } catch (err) {
    return { ...empty, error: (err as Error).message };
  } finally {
    try {
      db?.close();
    } catch {
      // already closed
    }
  }
}

/**
 * The restore test: copy the backup to a scratch folder, open the copy and read it back, then delete the copy.
 * It proves the file can actually be restored (it survives being copied and opens as a database with the core
 * tables) without touching the live database.
 */
export function restoreTest(file: string, scratchRoot: string = os.tmpdir()): VerifyResult {
  let scratch = '';
  try {
    scratch = fs.mkdtempSync(path.join(scratchRoot, 'pharmacore-restore-test-'));
    const copy = path.join(scratch, 'restored.db');
    fs.copyFileSync(file, copy);
    return verifySqliteFile(copy);
  } catch (err) {
    return { ok: false, tables: [], counts: {}, error: `restore test could not run: ${(err as Error).message}` };
  } finally {
    if (scratch) {
      try {
        fs.rmSync(scratch, { recursive: true, force: true });
      } catch {
        // temp cleanup only
      }
    }
  }
}

export interface SnapshotResult {
  ok: boolean;
  file?: string;
  sizeBytes?: number;
  error?: string;
}

/** Writes a verified snapshot of `sourceDb` into `backupDir`. Never leaves a partial or damaged file behind. */
export function createSqliteSnapshot(sourceDb: string, backupDir: string, now: Date = new Date()): SnapshotResult {
  if (!fs.existsSync(sourceDb)) return { ok: false, error: 'the database file does not exist yet' };
  try {
    fs.mkdirSync(backupDir, { recursive: true });
  } catch (err) {
    return { ok: false, error: `backup folder is not usable: ${(err as Error).message}` };
  }
  const finalName = `${BACKUP_PREFIX}${backupStamp(now)}.db`;
  const finalPath = path.join(backupDir, finalName);
  const partialPath = `${finalPath}.partial`;
  let source: DatabaseSyncType | null = null;
  try {
    removeIfExists(partialPath);
    const Database = loadSqlite();
    source = new Database(sourceDb, { timeout: 30_000 });
    source.exec(`VACUUM INTO '${partialPath.replace(/'/g, "''")}'`);
    source.close();
    source = null;
    try {
      fs.chmodSync(partialPath, 0o600);
    } catch {
      // not supported on every file system
    }
    const check = verifySqliteFile(partialPath);
    if (!check.ok) {
      removeIfExists(partialPath);
      return { ok: false, error: `the new snapshot failed its check: ${check.error}` };
    }
    fsyncFile(partialPath);
    fs.renameSync(partialPath, finalPath);
    return { ok: true, file: finalName, sizeBytes: fs.statSync(finalPath).size };
  } catch (err) {
    removeIfExists(partialPath);
    return { ok: false, error: (err as Error).message };
  } finally {
    try {
      source?.close();
    } catch {
      // already closed
    }
  }
}

function fsyncFile(file: string): void {
  try {
    const fd = fs.openSync(file, 'r+');
    try {
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    // best effort
  }
}

function removeIfExists(file: string): void {
  try {
    fs.rmSync(file, { force: true });
  } catch {
    // ignore
  }
}

/**
 * Deletes the oldest routine backups beyond `keep`. Never touches files that are not routine backups
 * (pre-restore safety copies, exports) and never goes below one file.
 */
export function pruneRoutineBackups(dir: string, keep: number, protect: ReadonlySet<string> = new Set()): string[] {
  const limit = Math.max(1, Math.floor(keep));
  const all = listRoutineBackups(dir);
  const removed: string[] = [];
  for (const file of all.slice(limit)) {
    if (protect.has(file.name)) continue;
    try {
      fs.unlinkSync(path.join(dir, file.name));
      removed.push(file.name);
    } catch {
      // locked or already gone; the next run tries again
    }
  }
  return removed;
}
