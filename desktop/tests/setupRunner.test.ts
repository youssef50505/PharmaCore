import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConfigStore } from '../src/config/store';
import { SetupStateStore } from '../src/setup/firstRun';
import { requestEngineJson } from '../src/setup/engineApi';
import { WizardDeps, checkFolder, createSetupRunner } from '../src/setup/wizard';
import type { SetupCompleteInput } from '../src/shared/types';

// The setup runner is driven with stub objects for the engine process and the window.
// The electron module is not loaded.

let dir: string;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-runner-'));
});
afterEach(() => fs.rmSync(dir, { recursive: true, force: true }));

const ADMIN = {
  pharmacyNameAr: 'صيدلية',
  pharmacyNameEn: 'Pharmacy',
  branchNameAr: 'الفرع',
  branchNameEn: 'Branch',
  ownerUsername: 'owner1',
  ownerFullNameAr: 'المالك',
  ownerFullNameEn: 'Owner',
  ownerPassword: 'a-long-password',
} as unknown as NonNullable<SetupCompleteInput['admin']>;

const baseInput = (over: Partial<SetupCompleteInput> = {}): SetupCompleteInput => ({
  mode: 'local',
  lanServerUrl: '',
  backup: { dir: '', enabled: true, intervalHours: 12, keep: 7, onExit: true },
  printer: { name: 'POS-80', paperWidthMm: 80, autoOpenCashDrawer: true },
  admin: ADMIN,
  ...over,
});

function rig(over: Partial<WizardDeps> = {}) {
  const configStore = new ConfigStore(dir);
  const stateStore = new SetupStateStore(dir);
  const calls: string[] = [];
  const sidecar = {
    setDirs: vi.fn(() => calls.push('setDirs')),
    start: vi.fn(async () => void calls.push('start')),
    getStatus: vi.fn(() => ({ apiUrl: 'http://127.0.0.1:8000', failure: undefined })),
  };
  const windowManager = { loadApp: vi.fn(async () => void calls.push('loadApp')), isShowingSplash: vi.fn(() => false) };
  const provision = vi.fn(async () => ({ ok: true }));
  const deps = {
    configStore,
    stateStore,
    sidecar,
    windowManager,
    getLoopbackPort: () => 18421,
    appVersion: '1.0.0',
    isPackaged: true,
    provision,
    log: { info: vi.fn(), warn: vi.fn() },
    ...over,
  } as unknown as WizardDeps;
  return { run: createSetupRunner(deps), configStore, stateStore, sidecar, windowManager, provision, calls, deps };
}

describe('createSetupRunner: local install', () => {
  it('saves settings, starts the engine, makes the owner, marks setup done and opens the app, in that order', async () => {
    const r = rig();
    expect(await r.run(baseInput())).toEqual({ ok: true });
    expect(r.calls).toEqual(['setDirs', 'start', 'loadApp']);
    const cfg = r.configStore.loadConfig();
    expect(cfg).toMatchObject({
      mode: 'local',
      autoBackupEnabled: true,
      autoBackupIntervalHours: 12,
      autoBackupKeep: 7,
      backupOnExit: true,
      printerName: 'POS-80',
      paperWidthMm: 80,
      silentPrint: true,
      autoOpenCashDrawer: true,
    });
    expect(r.provision).toHaveBeenCalledWith('http://127.0.0.1:8000', ADMIN, { enabled: true, intervalHours: 12, keep: 7 });
    expect(r.stateStore.load()).toMatchObject({ completed: true, reason: 'wizard', mode: 'local' });
  });
  it('waits up to 600 health attempts for the first engine start', async () => {
    const r = rig();
    await r.run(baseInput());
    expect(r.sidecar.start.mock.calls[0][1]).toEqual({ healthAttempts: 600 });
  });
  it('no printer name means silent printing is off', async () => {
    const r = rig();
    await r.run(baseInput({ printer: { name: '', paperWidthMm: 58, autoOpenCashDrawer: false } }));
    expect(r.configStore.loadConfig()).toMatchObject({ printerName: '', silentPrint: false, paperWidthMm: 58, autoOpenCashDrawer: false });
  });
  it('does not open the app while the loopback server has no port', async () => {
    const r = rig({ getLoopbackPort: () => 0 });
    expect(await r.run(baseInput())).toEqual({ ok: true });
    expect(r.windowManager.loadApp).not.toHaveBeenCalled();
  });
  it('an unusable backup folder stops before anything is saved', async () => {
    const r = rig({
      fsImpl: { mkdirSync: () => { throw new Error('read-only drive'); }, writeFileSync: vi.fn(), rmSync: vi.fn(), statfsSync: vi.fn() } as never,
    });
    const res = await r.run(baseInput({ backup: { dir: 'E:\\backups', enabled: true, intervalHours: 12, keep: 7, onExit: true } }));
    expect(res).toEqual({ ok: false, step: 'backup', code: 'folder_unusable', error: 'read-only drive' });
    expect(r.sidecar.start).not.toHaveBeenCalled();
    expect(r.stateStore.load()).toBeNull();
  });
  it('reports an engine start failure with the failure details and does not mark setup done', async () => {
    const failure = { code: 'x' } as never;
    const r = rig();
    r.sidecar.start.mockRejectedValueOnce(new Error('port busy'));
    r.sidecar.getStatus.mockReturnValue({ apiUrl: '', failure });
    const res = await r.run(baseInput());
    expect(res).toEqual({ ok: false, step: 'engine', code: 'engine_failed', error: 'port busy', failure });
    expect(r.stateStore.load()?.completed).toBe(false);
    expect(r.windowManager.loadApp).not.toHaveBeenCalled();
  });
  it('a refused owner account stops setup at the account step', async () => {
    const r = rig();
    r.provision.mockResolvedValueOnce({ ok: false, code: 'invalid', error: 'username taken' } as never);
    expect(await r.run(baseInput())).toEqual({ ok: false, step: 'account', code: 'invalid', error: 'username taken' });
    expect(r.stateStore.load()?.completed).toBe(false);
  });
  it('a failed engine backup setting only warns; setup still finishes', async () => {
    const r = rig();
    r.provision.mockResolvedValueOnce({ ok: true, code: 'backup_setting_failed', error: 'nope' } as never);
    expect(await r.run(baseInput())).toEqual({ ok: true });
    expect((r.deps.log as { warn: ReturnType<typeof vi.fn> }).warn).toHaveBeenCalledWith('Setup: nope');
  });
  it('a second Finish while the first is running is refused as busy', async () => {
    let release: () => void = () => undefined;
    const r = rig();
    r.sidecar.start.mockImplementationOnce(() => new Promise<void>((res) => (release = res)));
    const first = r.run(baseInput());
    const second = await r.run(baseInput());
    expect(second).toEqual({ ok: false, step: 'config', code: 'busy', error: 'Setup is already running.' });
    release();
    expect(await first).toEqual({ ok: true });
    expect(await r.run(baseInput())).toEqual({ ok: true }); // the flag is cleared afterwards
  });
  it('turns an unexpected throw into a finish-step error and clears the busy flag', async () => {
    const r = rig();
    r.sidecar.setDirs.mockImplementationOnce(() => {
      throw new Error('disk full');
    });
    expect(await r.run(baseInput())).toEqual({ ok: false, step: 'finish', error: 'disk full' });
    expect(await r.run(baseInput())).toEqual({ ok: true });
  });
});

describe('createSetupRunner: no admin supplied (needsOwnerAccount)', () => {
  it('demands an owner when the engine says setup is needed', async () => {
    const requestState = vi.fn(async () => ({ status: 200, json: { needs_setup: true } }));
    const r = rig({ requestState });
    expect(await r.run(baseInput({ admin: undefined }))).toEqual({
      ok: false,
      step: 'account',
      code: 'admin_required',
      error: 'An owner account is required for a new pharmacy.',
    });
    expect(requestState).toHaveBeenCalledWith('http://127.0.0.1:8000');
    expect(r.provision).not.toHaveBeenCalled();
  });
  it('finishes when the database already has accounts', async () => {
    const r = rig({ requestState: async () => ({ status: 200, json: { needs_setup: false } }) });
    expect(await r.run(baseInput({ admin: undefined }))).toEqual({ ok: true });
  });
  it('refuses to finish when the engine answers anything but 200, or cannot be asked (#2604)', async () => {
    expect(await rig({ requestState: async () => ({ status: 500, json: { needs_setup: true } }) }).run(baseInput({ admin: undefined }))).toMatchObject({ ok: false, step: 'account', code: 'owner_check_failed' });
    expect(await rig({ requestState: async () => { throw new Error('down'); } }).run(baseInput({ admin: undefined }))).toMatchObject({ ok: false, step: 'account', code: 'owner_check_failed' });
  });
});

describe('createSetupRunner: terminal (LAN) install', () => {
  it('refuses a bad server address before saving anything', async () => {
    const r = rig();
    const res = await r.run(baseInput({ mode: 'lan', lanServerUrl: 'ftp://192.168.1.5' }));
    expect(res.ok).toBe(false);
    expect(res).toMatchObject({ step: 'config', code: 'bad_server' });
    expect(r.sidecar.start).not.toHaveBeenCalled();
    expect(r.stateStore.load()).toBeNull();
  });
  it('saves the server address as origin, clears the backup folder, and never creates an owner', async () => {
    const r = rig();
    const res = await r.run(baseInput({ mode: 'lan', lanServerUrl: 'http://192.168.1.5:8000/', backup: { dir: 'D:\\x', enabled: false, intervalHours: 12, keep: 7, onExit: false } }));
    expect(res).toEqual({ ok: true });
    expect(r.configStore.loadConfig()).toMatchObject({ mode: 'lan', lanServerUrl: 'http://192.168.1.5:8000', backupDir: '' });
    expect(r.provision).not.toHaveBeenCalled();
    expect(r.stateStore.load()).toMatchObject({ completed: true, mode: 'lan' });
  });
});

describe('checkFolder', () => {
  it('writes and removes a probe file, then reports free space', () => {
    const f = path.join(dir, 'bk');
    const res = checkFolder(f);
    expect(res.ok).toBe(true);
    expect(res.freeBytes).toBeGreaterThan(0);
    expect(fs.readdirSync(f)).toEqual([]);
  });
  it('still ok, without a size, when free space cannot be read', () => {
    const res = checkFolder('x', { mkdirSync: vi.fn(), writeFileSync: vi.fn(), rmSync: vi.fn(), statfsSync: () => { throw new Error('no'); } } as never);
    expect(res).toEqual({ ok: true });
  });
});

describe('requestEngineJson', () => {
  let server: http.Server;
  let base: string;
  let seen: { method?: string; url?: string; headers: http.IncomingHttpHeaders; body: string };
  beforeEach(async () => {
    server = http.createServer((req, res) => {
      let body = '';
      req.on('data', (c) => (body += c));
      req.on('end', () => {
        seen = { method: req.method, url: req.url, headers: req.headers, body };
        if (req.url === '/empty') return void res.writeHead(204).end();
        if (req.url === '/html') return void res.writeHead(502).end('<html>bad gateway</html>');
        if (req.url === '/slow') return;
        res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ ok: true }));
      });
    });
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
  });
  afterEach(() => {
    server.closeAllConnections?.();
    server.close();
  });
  it('POSTs a JSON body with the bearer token and parses the answer', async () => {
    const res = await requestEngineJson(base, 'POST', '/api/setup', { body: { a: 1 }, token: 'tok' });
    expect(res).toEqual({ status: 200, json: { ok: true } });
    expect(seen.method).toBe('POST');
    expect(seen.body).toBe('{"a":1}');
    expect(seen.headers.authorization).toBe('Bearer tok');
    expect(seen.headers['content-type']).toBe('application/json');
    expect(seen.headers['content-length']).toBe('7');
  });
  it('GET sends no body and no content type', async () => {
    await requestEngineJson(base, 'GET', '/api/setup/state');
    expect(seen.body).toBe('');
    expect(seen.headers['content-type']).toBeUndefined();
    expect(seen.headers.authorization).toBeUndefined();
  });
  it('an empty or non-JSON answer gives json null with the real status', async () => {
    expect(await requestEngineJson(base, 'GET', '/empty')).toEqual({ status: 204, json: null });
    expect(await requestEngineJson(base, 'GET', '/html')).toEqual({ status: 502, json: null });
  });
  it('refuses any address that is not plain http on this PC', async () => {
    await expect(requestEngineJson('http://192.168.1.5:8000', 'GET', '/x')).rejects.toThrow('Setup only talks to the engine on this PC');
    await expect(requestEngineJson('https://127.0.0.1:8000', 'GET', '/x')).rejects.toThrow('Setup only talks to the engine on this PC');
    await expect(requestEngineJson(base, 'GET', 'http://evil.example/x')).rejects.toThrow('Setup only talks to the engine on this PC');
    await expect(requestEngineJson('not a url', 'GET', '/x')).rejects.toThrow('Invalid engine address');
  });
  it('gives up with a clear message when the engine does not answer in time', async () => {
    await expect(requestEngineJson(base, 'GET', '/slow', { timeoutMs: 100 })).rejects.toThrow('The engine did not answer in time');
  });
});
