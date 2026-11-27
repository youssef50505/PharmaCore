import { ChildProcess, SpawnOptions, spawn } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { getActiveApiTarget } from '../config/store';
import { RotatingFileLogger } from '../logging/logger';
import { DesktopConfig, DesktopEngineStatus, HealthCheckResult, UserDataDirs } from '../shared/types';
import { httpHealthCheck } from './health';

export interface LaunchSpec {
  kind: 'frozen' | 'python';
  command: string;
  cwd: string;
  args: string[];
  upgradeArgs: string[];
}

export interface SidecarManagerOptions {
  isPackaged: boolean;
  resourcesPath: string;
  repoRoot: string;
  appVersion: string;
  dirs: UserDataDirs;
  secretKey: string;
  logger: RotatingFileLogger;
  backendLogger: RotatingFileLogger;
  platform?: NodeJS.Platform;
  envSource?: NodeJS.ProcessEnv;
  spawnFn?: (command: string, args: string[], options: SpawnOptions) => ChildProcess;
  healthCheckFn?: (url: string, timeoutMs?: number) => Promise<HealthCheckResult>;
  existsSyncFn?: (filePath: string) => boolean;
  statSizeFn?: (filePath: string) => number;
  sleepFn?: (ms: number) => Promise<void>;
  backoffMs?: number[];
  maxRestarts?: number;
  healthPollAttempts?: number;
  healthPollIntervalMs?: number;
  stopGraceMs?: number;
}

const DEFAULT_BACKOFF_MS = [1000, 3000, 6000];
const DEFAULT_MAX_RESTARTS = 3;

export function resolveSqliteFilePath(databaseUrl: string, dataDir: string): string | null {
  const trimmed = databaseUrl.trim();
  if (!trimmed) {
    return path.join(dataDir, 'pharmacore.db');
  }
  if (/^sqlite:\/\/\//i.test(trimmed)) {
    const rawPath = trimmed.replace(/^sqlite:\/\/\//i, '');
    return rawPath;
  }
  return null;
}

export class SidecarManager extends EventEmitter {
  private readonly opts: Required<
    Pick<
      SidecarManagerOptions,
      | 'isPackaged'
      | 'resourcesPath'
      | 'repoRoot'
      | 'appVersion'
      | 'dirs'
      | 'secretKey'
      | 'logger'
      | 'backendLogger'
      | 'platform'
      | 'envSource'
      | 'spawnFn'
      | 'healthCheckFn'
      | 'existsSyncFn'
      | 'statSizeFn'
      | 'sleepFn'
      | 'backoffMs'
      | 'maxRestarts'
      | 'healthPollAttempts'
      | 'healthPollIntervalMs'
      | 'stopGraceMs'
    >
  >;

  private proc: ChildProcess | null = null;
  private currentConfig: DesktopConfig | null = null;
  private stopping = false;
  private restartTimer: NodeJS.Timeout | null = null;
  private status: DesktopEngineStatus;

  constructor(options: SidecarManagerOptions) {
    super();
    this.opts = {
      platform: process.platform,
      envSource: process.env,
      spawnFn: spawn,
      healthCheckFn: httpHealthCheck,
      existsSyncFn: fs.existsSync,
      statSizeFn: (p: string) => {
        try {
          return fs.statSync(p).size;
        } catch {
          return 0;
        }
      },
      sleepFn: (ms: number) => new Promise((resolve) => setTimeout(resolve, ms)),
      backoffMs: DEFAULT_BACKOFF_MS,
      maxRestarts: DEFAULT_MAX_RESTARTS,
      healthPollAttempts: 60,
      healthPollIntervalMs: 500,
      stopGraceMs: 3000,
      ...options,
    };

    this.status = {
      state: 'stopped',
      mode: 'local',
      apiUrl: 'http://127.0.0.1:18420',
      restarts: 0,
      version: this.opts.appVersion,
      isPackaged: this.opts.isPackaged,
    };
  }

  getStatus(): DesktopEngineStatus {
    return { ...this.status };
  }

  onStatusChange(cb: (status: DesktopEngineStatus) => void): () => void {
    this.on('status', cb);
    return () => {
      this.off('status', cb);
    };
  }

  private emitStatus(patch: Partial<DesktopEngineStatus>): void {
    this.status = {
      ...this.status,
      ...patch,
      version: this.opts.appVersion,
      isPackaged: this.opts.isPackaged,
    };
    this.emit('status', this.getStatus());
  }

  resolveBackendRoot(): string {
    return this.opts.isPackaged
      ? path.join(this.opts.resourcesPath, 'backend')
      : path.join(this.opts.repoRoot, 'backend');
  }

  resolvePythonExecutable(backendRoot: string): string {
    const envPython = this.opts.envSource.PHARMACORE_PYTHON || '';
    const candidates = [
      path.join(backendRoot, '.venv', 'Scripts', 'python.exe'),
      path.join(backendRoot, '.venv', 'bin', 'python'),
      envPython,
    ].filter(Boolean);

    for (const candidate of candidates) {
      if ((candidate.includes('/') || candidate.includes('\\')) && this.opts.existsSyncFn(candidate)) {
        return candidate;
      }
    }
    return this.opts.platform === 'win32' ? 'python' : 'python3';
  }

  resolveLaunchSpec(cfg: DesktopConfig): LaunchSpec {
    const exeName = this.opts.platform === 'win32' ? 'pharmacore-engine.exe' : 'pharmacore-engine';
    if (this.opts.isPackaged) {
      const frozenPath = path.join(this.opts.resourcesPath, 'engine', exeName);
      if (this.opts.existsSyncFn(frozenPath)) {
        return {
          kind: 'frozen',
          command: frozenPath,
          cwd: path.dirname(frozenPath),
          args: ['--host', '127.0.0.1', '--port', String(cfg.localPort)],
          upgradeArgs: ['--safe-upgrade'],
        };
      }
    }

    const backendRoot = this.resolveBackendRoot();
    const python = this.resolvePythonExecutable(backendRoot);
    return {
      kind: 'python',
      command: python,
      cwd: backendRoot,
      args: ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(cfg.localPort)],
      upgradeArgs: ['-m', 'app.modules.platform.safe_upgrade'],
    };
  }

  buildEnv(cfg: DesktopConfig): Record<string, string> {
    const dbPath = path.join(this.opts.dirs.dataDir, 'pharmacore.db').replace(/\\/g, '/');
    const explicitDemo = this.opts.envSource.PHARMACORE_DEMO_DATA;
    const demoData = explicitDemo !== undefined ? explicitDemo : this.opts.isPackaged ? '0' : '1';

    const baseEnv: Record<string, string> = {};
    for (const [key, value] of Object.entries(this.opts.envSource)) {
      if (typeof value === 'string') {
        baseEnv[key] = value;
      }
    }

    return {
      ...baseEnv,
      PHARMACORE_DATA_DIR: this.opts.dirs.dataDir,
      PHARMACORE_BACKUP_DIR: this.opts.dirs.backupDir,
      PHARMACORE_SECRET_KEY: this.opts.envSource.PHARMACORE_SECRET_KEY || this.opts.secretKey,
      PHARMACORE_DEMO_DATA: demoData,
      DATABASE_URL: cfg.databaseUrl.trim() || `sqlite:///${dbPath}`,
      PYTHONUNBUFFERED: '1',
    };
  }

  private hasExistingDatabase(cfg: DesktopConfig): boolean {
    const sqliteFile = resolveSqliteFilePath(cfg.databaseUrl, this.opts.dirs.dataDir);
    if (sqliteFile !== null) {
      return this.opts.existsSyncFn(sqliteFile) && this.opts.statSizeFn(sqliteFile) > 0;
    }
    // External database URL (e.g. PostgreSQL): run safe upgrade (idempotent on empty or populated DB)
    return cfg.databaseUrl.trim().length > 0;
  }

  async runSafeUpgradeIfNeeded(
    cfg: DesktopConfig,
    spec: LaunchSpec,
    env: Record<string, string>
  ): Promise<{ ran: boolean; ok: boolean; code?: number }> {
    if (!this.hasExistingDatabase(cfg)) {
      this.opts.logger.info('Fresh database detected — skipping pre-start safe_upgrade');
      return { ran: false, ok: true };
    }

    this.opts.logger.info(`Running pre-start safe_upgrade (${spec.command} ${spec.upgradeArgs.join(' ')})`);

    return new Promise((resolve) => {
      let settled = false;
      let proc: ChildProcess;

      try {
        proc = this.opts.spawnFn(spec.command, spec.upgradeArgs, {
          cwd: spec.cwd,
          env,
          windowsHide: true,
          stdio: ['ignore', 'pipe', 'pipe'],
        });
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : String(err);
        this.opts.logger.warn(`safe_upgrade failed to spawn: ${msg}`);
        resolve({ ran: true, ok: false, code: -1 });
        return;
      }

      proc.stdout?.on('data', (chunk: Buffer | string) => this.opts.backendLogger.writeRaw(chunk));
      proc.stderr?.on('data', (chunk: Buffer | string) => this.opts.backendLogger.writeRaw(chunk));

      const timer = setTimeout(() => {
        if (!settled) {
          settled = true;
          this.opts.logger.warn('safe_upgrade timed out after 60s; continuing startup');
          try {
            proc.kill();
          } catch {
            // ignore
          }
          resolve({ ran: true, ok: false, code: -2 });
        }
      }, 60_000);

      proc.once('error', (err) => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          this.opts.logger.warn(`safe_upgrade process error: ${err.message}`);
          resolve({ ran: true, ok: false, code: -1 });
        }
      });

      proc.once('exit', (code) => {
        if (!settled) {
          settled = true;
          clearTimeout(timer);
          const ok = code === 0;
          if (ok) {
            this.opts.logger.info('safe_upgrade completed cleanly');
          } else {
            this.opts.logger.warn(`safe_upgrade exited with code ${String(code)}`);
          }
          resolve({ ran: true, ok, code: code ?? -1 });
        }
      });
    });
  }

  async start(cfg: DesktopConfig, options: { resetRestarts?: boolean } = {}): Promise<void> {
    const resetRestarts = options.resetRestarts ?? true;
    await this.stop({ silentStatus: true });
    this.currentConfig = { ...cfg };
    this.stopping = false;

    const apiUrl = getActiveApiTarget(cfg);
    if (cfg.mode === 'lan') {
      this.opts.logger.info(`Configured in LAN mode targeting ${apiUrl}`);
      this.emitStatus({
        state: 'lan',
        mode: 'lan',
        apiUrl,
        pid: undefined,
        restarts: 0,
        lastError: undefined,
      });
      return;
    }

    const restarts = resetRestarts ? 0 : this.status.restarts;
    this.emitStatus({
      state: restarts > 0 ? 'restarting' : 'starting',
      mode: 'local',
      apiUrl,
      pid: undefined,
      restarts,
      lastError: resetRestarts ? undefined : this.status.lastError,
    });

    await this.launchLocalProcess(cfg);
  }

  private async launchLocalProcess(cfg: DesktopConfig): Promise<void> {
    const spec = this.resolveLaunchSpec(cfg);
    const env = this.buildEnv(cfg);
    const localUrl = `http://127.0.0.1:${cfg.localPort}`;

    await this.runSafeUpgradeIfNeeded(cfg, spec, env);

    if (this.stopping) {
      return;
    }

    this.opts.logger.info(`Spawning local backend [${spec.kind}]: ${spec.command} ${spec.args.join(' ')}`);

    let proc: ChildProcess;
    try {
      proc = this.opts.spawnFn(spec.command, spec.args, {
        cwd: spec.cwd,
        env,
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      this.opts.logger.error(`Failed to spawn backend: ${msg}`);
      this.emitStatus({ state: 'error', apiUrl: localUrl, lastError: msg, pid: undefined });
      throw new Error(msg);
    }

    this.proc = proc;

    proc.stdout?.on('data', (chunk: Buffer | string) => this.opts.backendLogger.writeRaw(chunk));
    proc.stderr?.on('data', (chunk: Buffer | string) => this.opts.backendLogger.writeRaw(chunk));

    let spawnError: Error | null = null;
    proc.on('error', (err) => {
      spawnError = err;
      this.opts.logger.error(`Backend process error: ${err.message}`);
    });

    let exitedEarly = false;
    let earlyExitDetail = '';
    proc.once('exit', (code, signal) => {
      exitedEarly = true;
      earlyExitDetail = `Backend exited with code ${String(code)}${signal ? ` (signal ${signal})` : ''}`;
      this.handleProcessExit(proc, code, signal);
    });

    for (let attempt = 0; attempt < this.opts.healthPollAttempts; attempt++) {
      if (this.stopping) return;
      if (spawnError) {
        const msg = `Failed to start backend process: ${(spawnError as Error).message}`;
        this.emitStatus({ state: 'error', apiUrl: localUrl, lastError: msg, pid: undefined });
        throw new Error(msg);
      }
      if (exitedEarly) {
        this.emitStatus({ state: 'error', apiUrl: localUrl, lastError: earlyExitDetail, pid: undefined });
        throw new Error(`${earlyExitDetail}. Check logs at ${this.opts.backendLogger.filePath}`);
      }
      const check = await this.opts.healthCheckFn(localUrl, 800);
      if (check.ok) {
        this.opts.logger.info(`Local backend healthy on ${localUrl} (pid=${proc.pid ?? 'n/a'})`);
        this.emitStatus({
          state: 'running',
          mode: 'local',
          apiUrl: localUrl,
          pid: proc.pid,
          lastError: undefined,
        });
        return;
      }
      await this.opts.sleepFn(this.opts.healthPollIntervalMs);
    }

    const timeoutMsg = `FastAPI local engine did not respond on ${localUrl}/api/health. Check logs at ${this.opts.backendLogger.filePath}`;
    this.opts.logger.error(timeoutMsg);
    this.emitStatus({ state: 'error', apiUrl: localUrl, lastError: timeoutMsg, pid: proc.pid });
    throw new Error(timeoutMsg);
  }

  private handleProcessExit(exitedProc: ChildProcess, code: number | null, signal: NodeJS.Signals | null): void {
    if (this.proc === exitedProc) {
      this.proc = null;
    }

    if (this.stopping || !this.currentConfig || this.currentConfig.mode !== 'local') {
      return;
    }

    const detail = `Backend process exited unexpectedly (code=${String(code)}, signal=${String(signal)})`;
    this.opts.logger.warn(detail);

    // Only auto-restart via watchdog if the backend had reached running or was already in crash recovery
    if (this.status.state !== 'running' && this.status.state !== 'restarting') {
      return;
    }

    if (this.status.restarts >= this.opts.maxRestarts) {
      const fatalMsg = `${detail}. Exceeded max automatic restarts (${this.opts.maxRestarts}).`;
      this.opts.logger.error(fatalMsg);
      this.emitStatus({
        state: 'error',
        pid: undefined,
        lastError: fatalMsg,
      });
      return;
    }

    const attemptIndex = this.status.restarts;
    const delayMs = this.opts.backoffMs[attemptIndex] ?? this.opts.backoffMs[this.opts.backoffMs.length - 1] ?? 6000;
    const nextRestarts = this.status.restarts + 1;

    this.opts.logger.warn(`Scheduling backend auto-restart #${nextRestarts} in ${delayMs}ms`);
    this.emitStatus({
      state: 'restarting',
      pid: undefined,
      restarts: nextRestarts,
      lastError: detail,
    });

    const cfgSnapshot = { ...this.currentConfig };
    this.restartTimer = setTimeout(() => {
      this.restartTimer = null;
      if (this.stopping || !this.currentConfig || this.currentConfig.mode !== 'local') {
        return;
      }
      this.launchLocalProcess(cfgSnapshot).catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : String(err);
        this.opts.logger.error(`Auto-restart #${nextRestarts} failed: ${msg}`);
        if (this.status.restarts < this.opts.maxRestarts && !this.stopping) {
          this.handleRestartFailure(msg);
        } else {
          this.emitStatus({ state: 'error', pid: undefined, lastError: msg });
        }
      });
    }, delayMs);
  }

  private handleRestartFailure(reason: string): void {
    if (this.stopping || !this.currentConfig || this.currentConfig.mode !== 'local') {
      return;
    }
    if (this.status.restarts >= this.opts.maxRestarts) {
      this.emitStatus({ state: 'error', pid: undefined, lastError: reason });
      return;
    }
    const attemptIndex = this.status.restarts;
    const delayMs = this.opts.backoffMs[attemptIndex] ?? this.opts.backoffMs[this.opts.backoffMs.length - 1] ?? 6000;
    const nextRestarts = this.status.restarts + 1;

    this.emitStatus({
      state: 'restarting',
      pid: undefined,
      restarts: nextRestarts,
      lastError: reason,
    });

    const cfgSnapshot = { ...this.currentConfig };
    this.restartTimer = setTimeout(() => {
      this.restartTimer = null;
      if (this.stopping) return;
      this.launchLocalProcess(cfgSnapshot).catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : String(err);
        this.handleRestartFailure(msg);
      });
    }, delayMs);
  }

  async stop(options: { silentStatus?: boolean } = {}): Promise<void> {
    this.stopping = true;
    if (this.restartTimer) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }

    const proc = this.proc;
    this.proc = null;

    if (proc && !proc.killed) {
      await new Promise<void>((resolve) => {
        let done = false;
        const finish = () => {
          if (!done) {
            done = true;
            resolve();
          }
        };

        const timer = setTimeout(() => {
          try {
            if (this.opts.platform === 'win32' && proc.pid) {
              this.opts.spawnFn('taskkill', ['/pid', String(proc.pid), '/f', '/t'], {
                windowsHide: true,
              });
            } else {
              proc.kill('SIGKILL');
            }
          } catch {
            // ignore force kill errors
          }
          finish();
        }, this.opts.stopGraceMs);

        proc.once('exit', () => {
          clearTimeout(timer);
          finish();
        });

        try {
          proc.kill();
        } catch {
          clearTimeout(timer);
          finish();
        }
      });
    }

    if (!options.silentStatus) {
      this.emitStatus({
        state: 'stopped',
        pid: undefined,
      });
    }
  }
}
