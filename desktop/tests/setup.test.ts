import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { DEFAULT_CONFIG, normalizeConfig } from '../src/config/store';
import { decideWizard, SetupStateStore } from '../src/setup/firstRun';
import { provisionOwner, RequestFn } from '../src/setup/provision';
import { checkFolder } from '../src/setup/wizard';

const admin = { pharmacyNameAr: 'ص', pharmacyNameEn: 'P', branchNameAr: 'ف', branchNameEn: 'B', ownerUsername: 'owner', ownerFullNameAr: 'م', ownerFullNameEn: 'O', ownerPassword: 'longenough1' };
const backup = { enabled: true, intervalHours: 12, keep: 14 };
const res = (status: number, json: unknown = {}) => ({ status, json, text: '' }) as never;

describe('decideWizard', () => {
  const base = { isPackaged: true, env: {}, state: null, configExists: false, databaseExists: false };
  it('runs on a fresh packaged install', () => expect(decideWizard(base)).toEqual({ run: true }));
  it('never runs again once completed', () => expect(decideWizard({ ...base, state: { version: 1, completed: true } }).run).toBe(false));
  it('treats a reinstall with data as existing, not new', () => {
    expect(decideWizard({ ...base, databaseExists: true })).toEqual({ run: false, markDone: 'existing-install' });
  });
  it('does not run in development unless forced', () => {
    expect(decideWizard({ ...base, isPackaged: false }).run).toBe(false);
    expect(decideWizard({ ...base, isPackaged: false, env: { PHARMACORE_FORCE_SETUP_WIZARD: '1' } }).run).toBe(true);
  });
  it('can be skipped, and resumes an unfinished run', () => {
    expect(decideWizard({ ...base, env: { PHARMACORE_SKIP_SETUP_WIZARD: '1' } })).toEqual({ run: false, markDone: 'skipped' });
    expect(decideWizard({ ...base, configExists: true, state: { version: 1, completed: false } }).run).toBe(true);
  });
});

describe('SetupStateStore', () => {
  let dir: string;
  beforeEach(() => { dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-setup-')); });
  afterEach(() => fs.rmSync(dir, { recursive: true, force: true }));
  it('round-trips and tolerates garbage', () => {
    const s = new SetupStateStore(dir);
    expect(s.load()).toBeNull();
    s.markStarted();
    expect(s.load()?.completed).toBe(false);
    s.markDone('wizard');
    expect(s.load()?.completed).toBe(true);
    fs.writeFileSync(path.join(dir, 'setup-state.json'), '{{{');
    expect(s.load()).toBeNull();
  });
  it('checks a backup folder is writable', () => {
    expect(checkFolder(dir).ok).toBe(true);
    const file = path.join(dir, 'f'); fs.writeFileSync(file, 'x');
    expect(checkFolder(path.join(file, 'sub')).ok).toBe(false);
  });
});

describe('provisionOwner', () => {
  it('creates the owner then switches on engine backups', async () => {
    const calls: string[] = [];
    const bodies: unknown[] = [];
    const req: RequestFn = async (_u, method, p, o) => {
      calls.push(`${method} ${p}`); bodies.push(o?.body);
      if (p === '/api/setup/state') return res(200, { needs_setup: true });
      if (p === '/api/setup/bootstrap') return res(200);
      if (p === '/api/auth/login') return res(200, { access_token: 't' });
      return res(200);
    };
    const r = await provisionOwner('http://127.0.0.1:1', admin, backup, req);
    expect(r).toEqual({ ok: true });
    expect(calls).toEqual(['GET /api/setup/state', 'POST /api/setup/bootstrap', 'POST /api/auth/login', 'PUT /api/settings']);
    expect(JSON.stringify(bodies[3])).toContain('backup_auto_enabled');
  });
  it('does nothing when the database already has accounts', async () => {
    const r = await provisionOwner('u', admin, backup, async () => res(200, { needs_setup: false }));
    expect(r.code).toBe('already_set_up');
  });
  it('maps validation errors and engine failures', async () => {
    const state = (s: number): RequestFn => async (_u, _m, p) => (p === '/api/setup/state' ? res(200, { needs_setup: true }) : res(s, { detail: 'weak password' }));
    expect(await provisionOwner('u', admin, backup, state(422))).toMatchObject({ ok: false, code: 'invalid', error: 'weak password' });
    expect(await provisionOwner('u', admin, backup, state(500))).toMatchObject({ ok: false, code: 'engine_error' });
    expect((await provisionOwner('u', admin, backup, async () => { throw new Error('down'); })).ok).toBe(false);
  });
  it('keeps the account when only the backup setting fails', async () => {
    const req: RequestFn = async (_u, _m, p) => (p === '/api/setup/state' ? res(200, { needs_setup: true }) : p === '/api/auth/login' ? res(401) : res(200));
    expect(await provisionOwner('u', admin, backup, req)).toMatchObject({ ok: true, code: 'backup_setting_failed' });
  });
});

describe('backup config fields', () => {
  it('defaults to automatic backups and clamps bad values', () => {
    expect(DEFAULT_CONFIG.autoBackupEnabled).toBe(true);
    const n = normalizeConfig({ autoBackupIntervalHours: 99999, autoBackupKeep: 0 });
    expect(n.autoBackupIntervalHours).toBeLessThanOrEqual(168);
    expect(n.autoBackupKeep).toBeGreaterThanOrEqual(3);
  });
});
