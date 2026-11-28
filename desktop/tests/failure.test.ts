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
