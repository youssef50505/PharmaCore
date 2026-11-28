import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createSqliteSnapshot, isRoutineBackupName, listRoutineBackups, loadSqlite, pruneRoutineBackups, restoreTest, verifySqliteFile } from '../src/backup/sqliteBackup';

let dir: string;
beforeEach(() => { dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-bk-')); });
afterEach(() => { fs.rmSync(dir, { recursive: true, force: true }); });

function makeDb(file: string, withData = true) {
  const DatabaseSync = loadSqlite();
  const db = new DatabaseSync(file);
  db.exec('CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT); CREATE TABLE medicines (id INTEGER PRIMARY KEY, name TEXT);');
  if (withData) db.exec("INSERT INTO users (name) VALUES ('owner'); INSERT INTO medicines (name) VALUES ('Panadol'), ('Augmentin');");
  db.close();
}

describe('sqlite snapshot', () => {
  it('writes a verified copy that passes a restore test', () => {
    const src = path.join(dir, 'pharmacore.db');
    makeDb(src);
    const out = createSqliteSnapshot(src, path.join(dir, 'backups'), new Date('2026-11-28T10:00:00Z'));
    expect(out.ok).toBe(true);
    expect(out.file!).toMatch(/^pharmacore_backup_.*\.db$/);
    const verified = verifySqliteFile(path.join(dir, 'backups', out.file!));
    expect(verified.ok).toBe(true);
    expect(verified.counts.medicines).toBe(2);
    expect(restoreTest(path.join(dir, 'backups', out.file!), dir).ok).toBe(true);
    expect(fs.readdirSync(path.join(dir, 'backups')).some((f) => f.endsWith('.partial'))).toBe(false);
  });
  it('fails cleanly when the database is missing', () => {
    expect(createSqliteSnapshot(path.join(dir, 'none.db'), path.join(dir, 'b')).ok).toBe(false);
  });
  it('rejects a corrupt file', () => {
    const bad = path.join(dir, 'pharmacore_backup_x.db');
    fs.writeFileSync(bad, 'this is not a database'.repeat(50));
    expect(verifySqliteFile(bad).ok).toBe(false);
    expect(restoreTest(bad, dir).ok).toBe(false);
  });
  it('rejects a database without the core tables', () => {
    const f = path.join(dir, 'other.db');
    const DatabaseSync = loadSqlite();
    const db = new DatabaseSync(f); db.exec('CREATE TABLE t (a)'); db.close();
    expect(verifySqliteFile(f).ok).toBe(false);
  });
});

describe('retention', () => {
  it('keeps the newest N routine backups and leaves other files alone', () => {
    const b = path.join(dir, 'b'); fs.mkdirSync(b);
    for (let i = 0; i < 5; i++) {
      const f = path.join(b, `pharmacore_backup_2026112${i}_100000.db`);
      fs.writeFileSync(f, 'x');
      const t = new Date(2026, 10, 20 + i); fs.utimesSync(f, t, t);
    }
    fs.writeFileSync(path.join(b, 'pre_restore_copy.db'), 'keep me');
    const removed = pruneRoutineBackups(b, 2);
    expect(removed).toHaveLength(3);
    expect(listRoutineBackups(b)).toHaveLength(2);
    expect(fs.existsSync(path.join(b, 'pre_restore_copy.db'))).toBe(true);
    expect(isRoutineBackupName('pre_restore_copy.db')).toBe(false);
  });
  it('never deletes the last backup', () => {
    const b = path.join(dir, 'b'); fs.mkdirSync(b);
    fs.writeFileSync(path.join(b, 'pharmacore_backup_20261120_100000.db'), 'x');
    expect(pruneRoutineBackups(b, 0)).toHaveLength(0);
  });
});
