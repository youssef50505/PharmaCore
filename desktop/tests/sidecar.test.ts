import { ChildProcess } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { PassThrough } from 'node:stream';
import { afterEach, describe, expect, it } from 'vitest';
import { DEFAULT_CONFIG } from '../src/config/store';
import { RotatingFileLogger, resolveLogFilePath } from '../src/logging/logger';
import { DesktopEngineStatus, UserDataDirs } from '../src/shared/types';
import { httpHealthCheck } from '../src/sidecar/health';
import { SidecarManager } from '../src/sidecar/manager';

class FakeChildProcess extends EventEmitter {
  public pid: number;
  public killed = false;
  public stdout = new PassThrough();
  public stderr = new PassThrough();

  constructor(pid: number) {
    super();
    this.pid = pid;
  }

  kill(): boolean {
    if (!this.killed) {
      this.killed = true;
      setImmediate(() => this.emit('exit', 0, 'SIGTERM'));
    }
    return true;
  }
}

const tempDirs: string[] = [];
const cleanups: Array<() => Promise<void>> = [];

function makeDirs(): UserDataDirs {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-sidecar-'));
  tempDirs.push(userData);
  const dataDir = path.join(userData, 'data');
  const backupDir = path.join(userData, 'backups');
  const logDir = path.join(userData, 'logs');
  for (const d of [dataDir, backupDir, logDir]) {
    fs.mkdirSync(d, { recursive: true });
  }
  return { userData, dataDir, backupDir, logDir };
}

afterEach(async () => {
  while (cleanups.length > 0) {
    await cleanups.pop()!();
  }
  while (tempDirs.length > 0) {
    fs.rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

describe('SidecarManager binary resolution, env, safe_upgrade, and crash watchdog', () => {
  it('resolves frozen binary when packaged & present, and sets PHARMACORE_DEMO_DATA=0', () => {
    const dirs = makeDirs();
    const resourcesPath = path.join(dirs.userData, 'resources');
    const frozenExe = path.join(resourcesPath, 'engine', 'pharmacore-engine.exe');

    const mgr = new SidecarManager({
      isPackaged: true,
      resourcesPath,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'a'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'win32',
      envSource: {},
      existsSyncFn: (p) => path.normalize(p) === path.normalize(frozenExe),
    });

    const spec = mgr.resolveLaunchSpec(DEFAULT_CONFIG);
    expect(spec.kind).toBe('frozen');
    expect(spec.command).toBe(frozenExe);
    expect(spec.upgradeArgs).toEqual(['--safe-upgrade']);

    const env = mgr.buildEnv(DEFAULT_CONFIG);
    expect(env.PHARMACORE_DEMO_DATA).toBe('0');
    expect(env.PHARMACORE_DATA_DIR).toBe(dirs.dataDir);
    expect(env.PHARMACORE_BACKUP_DIR).toBe(dirs.backupDir);
  });

  it('defaults PHARMACORE_DEMO_DATA=1 in dev mode and respects explicit env override in packaged mode', () => {
    const dirs = makeDirs();
    const venvPy = path.join(dirs.userData, 'backend', '.venv', 'Scripts', 'python.exe');

    const devMgr = new SidecarManager({
      isPackaged: false,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'b'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'win32',
      envSource: {},
      existsSyncFn: (p) => path.normalize(p) === path.normalize(venvPy),
    });

    const spec = devMgr.resolveLaunchSpec(DEFAULT_CONFIG);
    expect(spec.kind).toBe('python');
    expect(spec.command).toBe(venvPy);
    expect(spec.upgradeArgs).toEqual(['-m', 'app.modules.platform.safe_upgrade']);
    expect(devMgr.buildEnv(DEFAULT_CONFIG).PHARMACORE_DEMO_DATA).toBe('1');

    const overrideMgr = new SidecarManager({
      isPackaged: true,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'b'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'win32',
      envSource: { PHARMACORE_DEMO_DATA: '1' },
      existsSyncFn: () => false,
    });
    expect(overrideMgr.buildEnv(DEFAULT_CONFIG).PHARMACORE_DEMO_DATA).toBe('1');
  });

  it('skips safe_upgrade on fresh DB and runs safe_upgrade before uvicorn when DB exists', async () => {
    const dirs = makeDirs();
    const spawnedCalls: Array<{ cmd: string; args: string[] }> = [];
    let pidCounter = 2000;

    const mgr = new SidecarManager({
      isPackaged: false,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'c'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'win32',
      envSource: {},
      // Nothing answers before the engine is spawned (the manager checks that the port is free first).
      healthCheckFn: async () => ({ ok: spawnedCalls.some((c) => c.args.includes('uvicorn')), latencyMs: 5 }),
      sleepFn: async () => {},
      spawnFn: (cmd, args) => {
        spawnedCalls.push({ cmd, args });
        const proc = new FakeChildProcess(++pidCounter);
        if (args.includes('app.modules.platform.safe_upgrade')) {
          setImmediate(() => proc.emit('exit', 0, null));
        }
        return proc as unknown as ChildProcess;
      },
    });

    // Fresh DB: only uvicorn is spawned
    await mgr.start(DEFAULT_CONFIG);
    expect(spawnedCalls).toHaveLength(1);
    expect(spawnedCalls[0].args).toContain('uvicorn');
    await mgr.stop();

    // Existing DB: safe_upgrade runs first, then uvicorn
    spawnedCalls.length = 0;
    fs.writeFileSync(path.join(dirs.dataDir, 'pharmacore.db'), 'sqlite-content');
    await mgr.start(DEFAULT_CONFIG);
    expect(spawnedCalls).toHaveLength(2);
    expect(spawnedCalls[0].args).toEqual(['-m', 'app.modules.platform.safe_upgrade']);
    expect(spawnedCalls[1].args).toContain('uvicorn');
    await mgr.stop();
  });

  it('auto-restarts up to 3 times on unexpected crash then transitions to error state', async () => {
    const dirs = makeDirs();
    const children: FakeChildProcess[] = [];
    const states: DesktopEngineStatus['state'][] = [];
    let pidCounter = 5000;

    const mgr = new SidecarManager({
      isPackaged: false,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'd'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      backoffMs: [15, 20, 25],
      maxRestarts: 3,
      healthPollAttempts: 3,
      healthPollIntervalMs: 5,
      sleepFn: async () => {},
      healthCheckFn: async () => ({ ok: children.some((c) => !c.killed), latencyMs: 2 }),
      spawnFn: () => {
        const child = new FakeChildProcess(++pidCounter);
        children.push(child);
        return child as unknown as ChildProcess;
      },
    });

    mgr.onStatusChange((st) => states.push(st.state));
    await mgr.start(DEFAULT_CONFIG);
    expect(mgr.getStatus().state).toBe('running');

    // Crash initial process + 3 restarted processes -> 4th crash hits maxRestarts=3 -> 'error'
    for (let i = 0; i < 4; i++) {
      const active = children[children.length - 1];
      active.killed = true;
      active.emit('exit', 1, null);
      await new Promise((r) => setTimeout(r, 60));
    }

    expect(mgr.getStatus().state).toBe('error');
    expect(mgr.getStatus().restarts).toBe(3);
    expect(states.filter((s) => s === 'restarting').length).toBe(3);
    await mgr.stop();
  });

  it('switches cleanly to LAN mode without spawning local python', async () => {
    const dirs = makeDirs();
    let spawnCount = 0;
    const mgr = new SidecarManager({
      isPackaged: false,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'e'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      spawnFn: () => {
        spawnCount += 1;
        return new FakeChildProcess(1) as unknown as ChildProcess;
      },
    });

    await mgr.start({ ...DEFAULT_CONFIG, mode: 'lan', lanServerUrl: 'http://192.168.1.50:8000' });
    expect(spawnCount).toBe(0);
    expect(mgr.getStatus().state).toBe('lan');
    expect(mgr.getStatus().apiUrl).toBe('http://192.168.1.50:8000');
  });
});

describe('Engine health check', () => {
  it('reads the system name from the health answer of any HTTP server', async () => {
    const pharmaServer = http.createServer((req, res) => {
      if (req.url === '/api/health') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v1.0.1', mode: 'pharmacy-management-v1' }));
        return;
      }
      res.writeHead(404);
      res.end();
    });

    const otherServer = http.createServer((_req, res) => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'ok', system: 'Unrelated Router UI' }));
    });

    await new Promise<void>((r) => pharmaServer.listen(0, '127.0.0.1', () => r()));
    await new Promise<void>((r) => otherServer.listen(0, '127.0.0.1', () => r()));
    cleanups.push(() => new Promise<void>((r) => pharmaServer.close(() => r())));
    cleanups.push(() => new Promise<void>((r) => otherServer.close(() => r())));

    const pharmaUrl = `http://127.0.0.1:${(pharmaServer.address() as net.AddressInfo).port}`;
    const otherUrl = `http://127.0.0.1:${(otherServer.address() as net.AddressInfo).port}`;

    const check = await httpHealthCheck(pharmaUrl, 2000);
    expect(check.ok).toBe(true);
    expect(check.system).toBe('PharmaCore v1.0.1');

    // The unrelated server answers HTTP 200 too: engine health only proves the port answers.
    // Telling PharmaCore apart from look-alikes is discovery's job (tests/discovery.test.ts).
    expect((await httpHealthCheck(otherUrl, 2000)).system).toBe('Unrelated Router UI');
  });
});

describe('the notice an operator reads when the backup step is what failed', () => {
  it('does not tell them a backup exists when none was taken', async () => {
    const dirs = makeDirs();
    const statuses: DesktopEngineStatus[] = [];
    let pidCounter = 7000;
    const mgr = new SidecarManager({
      isPackaged: false,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'e'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'win32',
      envSource: {},
      healthCheckFn: async () => ({ ok: false, latencyMs: 2 }),
      sleepFn: async () => {},
      spawnFn: (_cmd, args) => {
        const proc = new FakeChildProcess(++pidCounter);
        if (args.includes('app.modules.platform.safe_upgrade')) {
          setImmediate(() => {
            proc.stdout.write('database: existing, revision: 0017, newest: 0019\n');
            proc.stdout.write('STOP: the backup failed (disk full). Nothing was changed. Fix the backup first, then run this again.\n');
            proc.emit('exit', 1, null);
          });
        }
        return proc as unknown as ChildProcess;
      },
    });
    mgr.on('status', (s: DesktopEngineStatus) => statuses.push(s));
    fs.writeFileSync(path.join(dirs.dataDir, 'pharmacore.db'), 'sqlite-content');

    await mgr.start(DEFAULT_CONFIG).catch(() => undefined);

    const failed = statuses.filter((s) => s.state === 'error').pop();
    expect(failed).toBeTruthy();
    expect(failed?.failure?.kind).toBe('backup_failed');
    expect(failed?.lastError ?? '').not.toMatch(/latest backup is in/i);
    expect(failed?.lastError ?? '').toMatch(/no new backup was taken/i);
  });
});

describe('a packaged install with no engine inside it', () => {
  it('does not try a python from PATH, and says the installation is incomplete', async () => {
    const dirs = makeDirs();
    const statuses: DesktopEngineStatus[] = [];
    let spawned = 0;
    const mgr = new SidecarManager({
      isPackaged: true,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'f'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'win32',
      envSource: {},
      healthCheckFn: async () => ({ ok: false, latencyMs: 2 }),
      sleepFn: async () => {},
      spawnFn: () => {
        spawned += 1;
        return new FakeChildProcess(9000) as unknown as ChildProcess;
      },
    });
    mgr.on('status', (s: DesktopEngineStatus) => statuses.push(s));

    await mgr.start(DEFAULT_CONFIG).catch(() => undefined);

    const failed = statuses.filter((s) => s.state === 'error').pop();
    expect(failed).toBeTruthy();
    expect(failed?.failure?.kind).toBe('install_incomplete');
    expect(spawned, 'nothing may be spawned: the interpreter on PATH is not ours and its dependencies are not installed').toBe(0);
    expect(failed?.failure?.steps.en.join(' ')).not.toMatch(/run the installer again/i);
  });
});
