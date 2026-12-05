/**
 * First engine start on a real PC can legitimately take much longer than the
 * default 30 s health budget (frozen exe unpack, antivirus scan, initial
 * schema build). The wizard passes a wider per-call budget for that start.
 * These tests pin the per-call override and the timeout message shape the
 * wizard maps to localized text.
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
import { UserDataDirs } from '../src/shared/types';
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
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-first-start-'));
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

/** Manager whose engine answers health checks only after `slowPolls` poll attempts. */
function slowEngineManager(
  dirs: UserDataDirs,
  slowPolls: number,
  extra: { healthStartBudgetMs?: number; healthPollAttempts?: number; healthPollIntervalMs?: number } = {}
): SidecarManager {
  let calls = 0;
  return new SidecarManager({
    isPackaged: false,
    resourcesPath: dirs.userData,
    repoRoot: dirs.userData,
    appVersion: '2.0.0',
    dirs,
    secretKey: 'f'.repeat(48),
    logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
    backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
    healthPollAttempts: 3,
    healthPollIntervalMs: 5,
    ...extra,
    sleepFn: async () => {},
    healthCheckFn: async () => {
      calls += 1;
      // Call 1 is the pre-spawn port probe and must stay "free"; the engine answers after slowPolls.
      return { ok: calls > 1 + slowPolls, latencyMs: 2 };
    },
    spawnFn: () => new FakeChildProcess(4242) as unknown as ChildProcess,
  });
}

describe('first engine start health budget', () => {
  it('a per-call healthAttempts budget tolerates an engine slower than the default budget', async () => {
    const mgr = slowEngineManager(makeDirs(), 5);
    await mgr.start(DEFAULT_CONFIG, { healthAttempts: 10 });
    expect(mgr.getStatus().state).toBe('running');
    await mgr.stop();
  });

  it('an engine that needs longer than the old 60 s budget is still waited for', async () => {
    // 15 000 polls at the 5 ms test interval is 75 s of waiting at the production 500 ms poll: past the budget
    // this code used to have (120 attempts), inside the one it has now. A cold CI runner and a fresh install
    // both land here, and the failure screen on a healthy engine is how a pharmacy loses a morning.
    const dirs = makeDirs();
    fs.writeFileSync(path.join(dirs.userData, 'engine-version.json'), JSON.stringify({ version: '2.0.0' }));
    const mgr = slowEngineManager(dirs, 15_000, { healthPollAttempts: undefined, healthPollIntervalMs: 5 });
    await mgr.start(DEFAULT_CONFIG);
    expect(mgr.getStatus().state).toBe('running');
    // and the log says it was still coming up, not stuck
    const log = fs.readFileSync(resolveLogFilePath(dirs.logDir, 'desktop'), 'utf8');
    expect(log).toMatch(/Engine still starting on http:\/\/127\.0\.0\.1:\d+: \d+s elapsed, no answer on \/api\/health yet/);
    await mgr.stop();
  });

  it('with a budget that is really too small the start fails, and the message says how long it waited', async () => {
    const dirs = makeDirs();
    // Same-version restart (marker already written): the default budget applies, no first-start grace.
    fs.writeFileSync(path.join(dirs.userData, 'engine-version.json'), JSON.stringify({ version: '2.0.0' }));
    const mgr = slowEngineManager(dirs, 5, { healthPollAttempts: undefined, healthStartBudgetMs: 20 });
    await expect(mgr.start(DEFAULT_CONFIG)).rejects.toThrow(/did not respond on http:\/\/127\.0\.0\.1:\d+\/api\/health within \d+s\. Check logs at /);
    await mgr.stop({ silentStatus: true });
  });
});
