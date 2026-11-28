import { ChildProcess } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { PassThrough } from 'node:stream';
import { afterEach, describe, expect, it } from 'vitest';
import { DEFAULT_CONFIG } from '../src/config/store';
import { RotatingFileLogger, resolveLogFilePath } from '../src/logging/logger';
import { UserDataDirs } from '../src/shared/types';
import { PortInUseError, SidecarManager, SidecarManagerOptions, UpgradeBlockedError } from '../src/sidecar/manager';

class FakeChild extends EventEmitter {
  killed = false;
  exitCode: number | null = null;
  stdout = new PassThrough();
  stderr = new PassThrough();
  constructor(public pid: number, private readonly exitOnKill = true) {
    super();
  }
  kill(): boolean {
    this.killed = true;
    if (this.exitOnKill) setImmediate(() => this.crash(0));
    return true;
  }
  crash(code: number): void {
    this.exitCode = code;
    this.emit('exit', code, null);
  }
}

const tempDirs: string[] = [];
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

afterEach(() => {
  while (tempDirs.length) fs.rmSync(tempDirs.pop()!, { recursive: true, force: true });
});

function makeDirs(withDatabase: boolean): UserDataDirs {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-harden-'));
  tempDirs.push(userData);
  const dirs = {
    userData,
    dataDir: path.join(userData, 'data'),
    backupDir: path.join(userData, 'backups'),
    logDir: path.join(userData, 'logs'),
  };
  for (const d of [dirs.dataDir, dirs.backupDir, dirs.logDir]) fs.mkdirSync(d, { recursive: true });
  if (withDatabase) fs.writeFileSync(path.join(dirs.dataDir, 'pharmacore.db'), 'existing-data');
  return dirs;
}

interface Harness {
  mgr: SidecarManager;
  engines: FakeChild[];
  upgrades: FakeChild[];
  setHealthy: (v: boolean) => void;
}

/** Engines answer health only while one is alive. `upgrade` decides how each safe_upgrade run ends. */
function harness(
  withDatabase: boolean,
  upgrade: (child: FakeChild) => void,
  extra: Partial<SidecarManagerOptions> = {}
): Harness {
  const dirs = makeDirs(withDatabase);
  const engines: FakeChild[] = [];
  const upgrades: FakeChild[] = [];
  let healthy = true;
  let pid = 100;
  const mgr = new SidecarManager({
    isPackaged: false,
    resourcesPath: dirs.userData,
    repoRoot: dirs.userData,
    appVersion: '2.0.0',
    dirs,
    secretKey: 'k'.repeat(48),
    logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
    backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
    platform: 'linux',
    envSource: {},
    backoffMs: [5, 5, 5],
    healthPollIntervalMs: 1,
    healthPollAttempts: 20,
    stopGraceMs: 20,
    sleepFn: (ms) => wait(Math.min(ms, 2)),
    watchdogIntervalMs: 0,
    healthCheckFn: async () => {
      const alive = engines.some((e) => e.exitCode === null && !e.killed);
      return { ok: healthy && alive, latencyMs: 1 };
    },
    spawnFn: (_cmd, args) => {
      const child = new FakeChild(++pid);
      if (args.includes('app.modules.platform.safe_upgrade')) {
        upgrades.push(child);
        upgrade(child);
      } else {
        engines.push(child);
      }
      return child as unknown as ChildProcess;
    },
    ...extra,
  });
  return { mgr, engines, upgrades, setHealthy: (v) => (healthy = v) };
}

describe('backup-before-upgrade enforcement', () => {
  it('does not start the engine when safe_upgrade fails (for example the backup failed)', async () => {
    const h = harness(true, (c) => setImmediate(() => c.crash(1)));
    await expect(h.mgr.start(DEFAULT_CONFIG)).rejects.toBeInstanceOf(UpgradeBlockedError);
    expect(h.engines).toHaveLength(0);
    const st = h.mgr.getStatus();
    expect(st.state).toBe('error');
    expect(st.lastError).toContain('code 1');
    expect(st.lastError).toContain('not started');
  });

  it('does not start the engine when safe_upgrade hangs past its timeout', async () => {
    const h = harness(true, () => {}, { upgradeTimeoutMs: 30 });
    await expect(h.mgr.start(DEFAULT_CONFIG)).rejects.toBeInstanceOf(UpgradeBlockedError);
    expect(h.engines).toHaveLength(0);
    expect(h.upgrades[0].killed).toBe(true);
    expect(h.mgr.getStatus().lastError).toContain('code -2');
  });

  it('starts the engine once safe_upgrade succeeds, and never retries a blocked upgrade in the background', async () => {
    const ok = harness(true, (c) => setImmediate(() => c.crash(0)));
    await ok.mgr.start(DEFAULT_CONFIG);
    expect(ok.mgr.getStatus().state).toBe('running');
    await ok.mgr.stop();

    const bad = harness(true, (c) => setImmediate(() => c.crash(1)));
    await expect(bad.mgr.start(DEFAULT_CONFIG)).rejects.toThrow();
    await wait(60);
    expect(bad.upgrades).toHaveLength(1);
  });

  it('skips the upgrade for a fresh database', async () => {
    const h = harness(false, () => {});
    await h.mgr.start(DEFAULT_CONFIG);
    expect(h.upgrades).toHaveLength(0);
    expect(h.mgr.getStatus().state).toBe('running');
    await h.mgr.stop();
  });
});

describe('port ownership', () => {
  it('refuses to report running when something else already answers on the port', async () => {
    const h = harness(false, () => {}, { healthCheckFn: async () => ({ ok: true, latencyMs: 1 }) });
    await expect(h.mgr.start(DEFAULT_CONFIG)).rejects.toBeInstanceOf(PortInUseError);
    expect(h.engines).toHaveLength(0);
    expect(h.mgr.getStatus().state).toBe('error');
    expect(h.mgr.getStatus().lastError).toContain(String(DEFAULT_CONFIG.localPort));
  });
});

describe('watchdog edge cases', () => {
  it('schedules exactly one restart when an engine dies during a restart attempt', async () => {
    const h = harness(false, () => {});
    await h.mgr.start(DEFAULT_CONFIG);
    expect(h.engines).toHaveLength(1);
    // The next engine dies before it ever becomes healthy.
    h.setHealthy(false);
    h.engines[0].crash(1);
    await wait(10);
    expect(h.engines).toHaveLength(2);
    h.engines[1].crash(1);
    const deadline = Date.now() + 2500;
    while (h.mgr.getStatus().state !== 'error' && Date.now() < deadline) {
      await wait(20);
    }
    // 1 initial + at most maxRestarts(3) restarts: never a doubled schedule from the same failure.
    expect(h.engines.length).toBeLessThanOrEqual(4);
    expect(h.mgr.getStatus().state).toBe('error');
    await h.mgr.stop();
  });

  it('resets the crash counter after a stable run so rare crashes never exhaust the budget', async () => {
    const h = harness(false, () => {}, { stableAfterMs: 25, maxRestarts: 2 });
    await h.mgr.start(DEFAULT_CONFIG);
    for (let i = 0; i < 5; i++) {
      h.engines[h.engines.length - 1].crash(1);
      await wait(15);
      expect(h.mgr.getStatus().state).toBe('running');
      expect(h.mgr.getStatus().restarts).toBe(1);
      await wait(40);
      expect(h.mgr.getStatus().restarts).toBe(0);
    }
    expect(h.engines).toHaveLength(6);
    await h.mgr.stop();
  });

  it('kills and restarts an engine that stays alive but stops answering health probes', async () => {
    const h = harness(false, () => {}, { watchdogIntervalMs: 10, watchdogFailureThreshold: 2 });
    await h.mgr.start(DEFAULT_CONFIG);
    expect(h.engines).toHaveLength(1);
    // The engine process stays alive; only its health answers stop. A fresh engine answers again.
    const hungHealth = h.engines[0];
    h.setHealthy(false);
    await wait(40);
    expect(hungHealth.killed).toBe(true);
    h.setHealthy(true);
    await wait(60);
    expect(h.engines.length).toBeGreaterThanOrEqual(2);
    expect(h.mgr.getStatus().state).toBe('running');
    await h.mgr.stop();
  });

  it('does not treat a deliberate stop as a crash', async () => {
    const h = harness(false, () => {});
    await h.mgr.start(DEFAULT_CONFIG);
    await h.mgr.stop();
    await wait(30);
    expect(h.engines).toHaveLength(1);
    expect(h.mgr.getStatus().state).toBe('stopped');
  });

  it('force-kills an engine that ignores the polite stop request', async () => {
    const dirs = makeDirs(false);
    const stubborn = new FakeChild(900, false);
    const forced: string[] = [];
    (stubborn as unknown as { kill: (sig?: string) => boolean }).kill = (sig?: string) => {
      stubborn.killed = true;
      forced.push(sig ?? 'SIGTERM');
      if (sig === 'SIGKILL') setImmediate(() => stubborn.crash(137));
      return true;
    };
    let spawned = false;
    const mgr = new SidecarManager({
      isPackaged: false,
      resourcesPath: dirs.userData,
      repoRoot: dirs.userData,
      appVersion: '2.0.0',
      dirs,
      secretKey: 'k'.repeat(48),
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      platform: 'linux',
      envSource: {},
      stopGraceMs: 15,
      watchdogIntervalMs: 0,
      sleepFn: async () => {},
      healthCheckFn: async () => ({ ok: spawned, latencyMs: 1 }),
      spawnFn: () => {
        spawned = true;
        return stubborn as unknown as ChildProcess;
      },
    });
    await mgr.start(DEFAULT_CONFIG);
    await mgr.stop();
    expect(forced).toEqual(['SIGTERM', 'SIGKILL']);
  });
});

describe('overlapping restarts', () => {
  it('ends with one live engine when start is called again while the first start is still polling', async () => {
    let slow = true;
    const h = harness(false, () => {}, {
      healthPollAttempts: 50,
      sleepFn: (ms) => wait(Math.min(ms, 3)),
    });
    const origHealth = (h.mgr as unknown as { opts: { healthCheckFn: () => Promise<{ ok: boolean; latencyMs: number }> } }).opts;
    const baseCheck = origHealth.healthCheckFn;
    origHealth.healthCheckFn = async () => (slow ? { ok: false, latencyMs: 1 } : baseCheck());
    const first = h.mgr.start(DEFAULT_CONFIG).catch(() => undefined);
    await wait(10);
    slow = false;
    await h.mgr.start(DEFAULT_CONFIG);
    await first;
    expect(h.mgr.getStatus().state).toBe('running');
    expect(h.engines.filter((e) => e.exitCode === null && !e.killed)).toHaveLength(1);
    await h.mgr.stop();
  });
});
