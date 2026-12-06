import { describe, expect, it } from 'vitest';
import { buildEngineFailure, classifyFailureKind, databaseIsNewerThanApp, TailBuffer } from '../src/sidecar/failure';

const base = { backupDir: '/b', logFile: '/l.log', phase: 'start' as const };

describe('engine failure classification', () => {
  it('recognises the schema guard refusing an old database', () => {
    const f = buildEngineFailure({ ...base, message: 'Backend exited with code 1', logTail: 'SchemaOutOfDate: database schema is older than this version' });
    expect(f.kind).toBe('schema_out_of_date');
    expect(f.canRunUpgrade).toBe(true);
    expect(f.title.ar.length).toBeGreaterThan(0);
    expect(f.steps.en.length).toBeGreaterThan(0);
  });
  it('treats a database newer than the app as an app update problem, not an upgrade', () => {
    const tail = 'database revision 0019 differs from the newest one, 0017 ';
    expect(databaseIsNewerThanApp(tail)).toBe(true);
    const f = buildEngineFailure({ ...base, message: 'x', logTail: tail });
    expect(f.canRunUpgrade).toBe(false);
  });
  it('detects a taken port', () => {
    expect(classifyFailureKind({ ...base, message: 'port busy', logTail: '', portInUse: true })).toBe('port_in_use');
  });
  it('falls back to a generic kind with technical details', () => {
    const f = buildEngineFailure({ ...base, message: 'weird', logTail: 'something odd' });
    expect(f.technical).toContain('something odd');
    expect(f.dataUntouched).toBeDefined();
  });
});

describe('TailBuffer', () => {
  it('keeps only the last lines', () => {
    const t = new TailBuffer();
    for (let i = 0; i < 10; i++) t.push(`line ${i}\n`);
    const text = t.tail(3);
    expect(text).toContain('line 9');
    expect(text).not.toContain('line 0');
  });
});

describe('a packaged install that never received an engine', () => {
  // The installer can be built without the frozen engine, and then the shell used to try a `python` from PATH and
  // classify whatever happened afterwards. On a customer's PC that is either no Python at all or somebody else's,
  // and both end on a screen whose first step is "run the installer again" - advice that cannot work, because the
  // installer never contained an engine.
  it('names the install as incomplete instead of blaming a missing interpreter', () => {
    const f = buildEngineFailure({ ...base, message: 'This installation has no engine.', logTail: '', installIncomplete: true });
    expect(f.kind).toBe('install_incomplete');
    expect(f.title.en).toMatch(/incomplete/i);
    expect(f.title.ar).toContain('غير مكتمل');
    expect(f.steps.en.join(' ')).toMatch(/download the PharmaCore installer again/i);
    expect(f.steps.en.join(' ')).not.toMatch(/run the installer again/i);
    expect(f.canRunUpgrade).toBe(false);
    expect(f.dataUntouched).toBe(true);
  });
});

describe('the upgrade screen and the backup it promises', () => {
  // safe_upgrade exits 1 for two different reasons: the backup step failed, or a migration stopped. Only the
  // second one leaves a backup behind. The screen used to say "a backup exists" for both, so the moment an
  // operator most needs one, the shell told them it was already there.
  const backupFailedTail = [
    'database: existing, revision: 0017, newest: 0019',
    'STOP: the backup failed (disk full). Nothing was changed. Fix the backup first, then run this again.',
  ].join('\n');

  it('does not claim a backup when the backup step is what failed', () => {
    const f = buildEngineFailure({ ...base, phase: 'upgrade', message: 'Database upgrade did not finish (code 1)', logTail: backupFailedTail });
    expect(f.kind).toBe('backup_failed');
    expect(f.summary.en).not.toMatch(/a backup exists/i);
    expect(f.summary.ar).not.toContain('وتوجد نسخة احتياطية');
    expect(f.steps.en.join(' ')).not.toMatch(/latest backup is in/i);
    expect(f.steps.ar.join(' ')).not.toContain('النسخة الاحتياطية الأخيرة');
  });

  it('still says the backup is there when a migration stopped after a good backup', () => {
    const f = buildEngineFailure({ ...base, phase: 'upgrade', message: 'Database upgrade did not finish (code 1)', logTail: 'Backup written to /b/backup-2026-12-06.db\nRunning upgrade 0018 -> 0019' });
    expect(f.kind).toBe('upgrade_blocked');
    expect(f.steps.en.join(' ')).toMatch(/latest backup is in/i);
  });
});
