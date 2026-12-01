/**
 * Post-update and post-upgrade engine starts get the wider first-start health
 * budget (fresh exe unpack + antivirus scan + migration aftermath), the
 * version marker records the healthy version, and the splash shows a distinct
 * "upgrading database" phase.
 */
import { ChildProcess } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { PassThrough } from 'node:stream';
import { afterEach, describe, expect, it } from 'vitest';
import { DEFAULT_CONFIG } from '../src/config/store';
import { RotatingFileLogger, resolveLogFilePath } from '../src/logging/logger';
import { DesktopEngineStatus, UserDataDirs } from '../src/shared/types';
import { SidecarManager } from '../src/sidecar/manager';

class FakeChildProcess extends EventEmitter {
  public killed = false;
  public stdout = new PassThrough();
  public stderr = new PassThrough();
  constructor(public pid: number) {
    super();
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
function makeDirs(): UserDataDirs {
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-launcher-'));
  tempDirs.push(userData);
  const dataDir = path.join(userData, 'data');
  const backupDir = path.join(userData, 'backups');
  const logDir = path.join(userData, 'logs');
  for (const d of [dataDir, backupDir, logDir]) fs.mkdirSync(d, { recursive: true });
  return { userData, dataDir, backupDir, logDir };
}

afterEach(() => {
  while (tempDirs.length > 0) fs.rmSync(tempDirs.pop()!, { recursive: true, force: true });
});

function buildManager(dirs: UserDataDirs, slowPolls: number, statuses?: DesktopEngineStatus[]): SidecarManager {
  let calls = 0;
  return new SidecarManager({
    isPackaged: false,
    resourcesPath: dirs.userData,
    repoRoot: dirs.userData,
    appVersion: '2.0.3',
    dirs,
    secretKey: 'a'.repeat(48),
    logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
    backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
    healthPollAttempts: 3,
    healthPollIntervalMs: 5,
    sleepFn: async () => {},
    healthCheckFn: async () => {
      calls += 1;
      return { ok: calls > 1 + slowPolls, latencyMs: 2 };
    },
    spawnFn: (_cmd: string, args: string[]) => {
      const proc = new FakeChildProcess(777);
      if (args.includes('app.modules.platform.safe_upgrade')) setImmediate(() => proc.emit('exit', 0, null));
      return proc as unknown as ChildProcess;
    },
  });
}

describe('post-update and post-upgrade start budget', () => {
  it('first start of a new app version (no marker) tolerates a slow engine and writes the marker', async () => {
    const dirs = makeDirs();
    const mgr = buildManager(dirs, 5);
    await mgr.start(DEFAULT_CONFIG);
    expect(mgr.getStatus().state).toBe('running');
    const marker = JSON.parse(fs.readFileSync(path.join(dirs.userData, 'engine-version.json'), 'utf-8'));
    expect(marker.version).toBe('2.0.3');
    await mgr.stop();
  });

  it('same-version start (marker written) keeps the default budget and times out on a slow engine', async () => {
    const dirs = makeDirs();
    fs.writeFileSync(path.join(dirs.userData, 'engine-version.json'), JSON.stringify({ version: '2.0.3' }));
    const mgr = buildManager(dirs, 5);
    await expect(mgr.start(DEFAULT_CONFIG)).rejects.toThrow(/did not respond on .* within \d+s/);
    await mgr.stop({ silentStatus: true });
  });

  it('a start right after a safe_upgrade run gets the wider budget and emits the upgrade phase', async () => {
    const dirs = makeDirs();
    fs.writeFileSync(path.join(dirs.dataDir, 'pharmacore.db'), 'sqlite-content');
    fs.writeFileSync(path.join(dirs.userData, 'engine-version.json'), JSON.stringify({ version: '2.0.3' }));
    const statuses: DesktopEngineStatus[] = [];
    const mgr = buildManager(dirs, 5, statuses);
    mgr.onStatusChange((st) => statuses.push({ ...st }));
    await mgr.start(DEFAULT_CONFIG);
    expect(mgr.getStatus().state).toBe('running');
    expect(statuses.some((st) => st.phase === 'upgrade')).toBe(true);
    expect(mgr.getStatus().phase).toBeUndefined();
    await mgr.stop();
  });

  it('splash.html renders a localized upgrading-database phase', () => {
    const splash = fs.readFileSync(path.join(__dirname, '..', 'assets', 'splash.html'), 'utf8');
    expect(splash).toContain("status.phase === 'upgrade'");
    expect(splash).toContain('تحديث قاعدة البيانات');
    expect(splash).toContain('Upgrading the database');
  });
});
