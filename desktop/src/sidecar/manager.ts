import { ChildProcess, SpawnOptions, spawn } from 'node:child_process';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { atomicWriteJson, getActiveApiTarget } from '../config/store';
import { RotatingFileLogger } from '../logging/logger';
import { DesktopConfig, DesktopEngineStatus, HealthCheckResult, UserDataDirs } from '../shared/types';
import { buildEngineFailure, TailBuffer } from './failure';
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
  /** Explicit attempt count for the start-up health wait. Overrides the time budget when set. */
  healthPollAttempts?: number;
  healthPollIntervalMs?: number;
  /**
   * How long a *live* engine may take to answer `/api/health` before the start counts as failed. A dead engine
   * still fails fast: an early exit or a spawn error is reported the moment it happens. The first start of a new
   * app version gets the wider first-start budget on top of this one.
   */
  healthStartBudgetMs?: number;
  stopGraceMs?: number;
  /** Longest a pre-start backup + migration may run before it counts as failed. */
  upgradeTimeoutMs?: number;
  /** A running engine that stays up this long is considered stable and its crash counter resets. */
  stableAfterMs?: number;
  /** How often a running engine is probed for hangs. 0 disables the hang watchdog. */
  watchdogIntervalMs?: number;
  /** Consecutive failed probes before a hung engine is killed and restarted. */
  watchdogFailureThreshold?: number;
}

const DEFAULT_BACKOFF_MS = [1000, 3000, 6000];
const DEFAULT_MAX_RESTARTS = 3;
const DEFAULT_UPGRADE_TIMEOUT_MS = 10 * 60_000;
/** How long a live engine may take to answer before the start is called failed (see healthStartBudgetMs). */
const DEFAULT_START_BUDGET_MS = 3 * 60_000;
/** A slow start logs a heartbeat this often, so the log says the engine is still coming up, not stuck. */
const START_HEARTBEAT_MS = 10_000;
const DEFAULT_STABLE_AFTER_MS = 2 * 60_000;
const DEFAULT_WATCHDOG_INTERVAL_MS = 15_000;
const DEFAULT_WATCHDOG_FAILURES = 3;

/** The configured local port is already answered by something else. */
export class PortInUseError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'PortInUseError';
  }
}

/** The pre-start backup or migration did not finish cleanly. The engine must not run on that database. */
export class UpgradeBlockedError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'UpgradeBlockedError';
  }
}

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
      | 'healthPollIntervalMs'
      | 'healthStartBudgetMs'
      | 'stopGraceMs'
      | 'upgradeTimeoutMs'
      | 'stableAfterMs'
      | 'watchdogIntervalMs'
      | 'watchdogFailureThreshold'
    >
  >;

  private proc: ChildProcess | null = null;
  private currentConfig: DesktopConfig | null = null;
  private stopping = false;
  private restartTimer: NodeJS.Timeout | null = null;
  private status: DesktopEngineStatus;
  private generation = 0;
  private launching = false;
  private stableTimer: NodeJS.Timeout | null = null;
  private watchdogTimer: NodeJS.Timeout | null = null;
  private watchdogBusy = false;
  private watchdogFailures = 0;
  /** Output of the current launch (upgrade step and engine), for the failure screen. */
  private readonly output = new TailBuffer();

  /** An attempt count the caller set explicitly (tests, a bespoke caller); unset means the time budget applies. */
  private readonly explicitAttempts?: number;

  constructor(options: SidecarManagerOptions) {
    super();
    this.explicitAttempts = options.healthPollAttempts;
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
      // A daily start on a slow pharmacy PC (spinning disk, antivirus scanning the onedir engine tree,
      // schema check and seed in the engine's lifespan) can outlast a minute even though nothing is wrong, and a
      // cold CI runner or a fresh install is slower still; the failure screen on a healthy-but-slow engine is how
      // pharmacies lose a morning. A genuinely dead engine still fails fast: an early exit is reported as soon as
      // it happens, not after the budget.
      healthStartBudgetMs: DEFAULT_START_BUDGET_MS,
      healthPollIntervalMs: 500,
      stopGraceMs: 3000,
      upgradeTimeoutMs: DEFAULT_UPGRADE_TIMEOUT_MS,
      stableAfterMs: DEFAULT_STABLE_AFTER_MS,
      watchdogIntervalMs: DEFAULT_WATCHDOG_INTERVAL_MS,
      watchdogFailureThreshold: DEFAULT_WATCHDOG_FAILURES,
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

  /** The backup folder can change in setup or Settings; the next engine start uses the new folders. */
  setDirs(dirs: UserDataDirs): void {
    this.opts.dirs = dirs;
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

  /** Records an error state together with a plain-language explanation of what went wrong. */
  private failWith(
    phase: 'upgrade' | 'start' | 'running',
    message: string,
    patch: Partial<DesktopEngineStatus>,
    extra: { exitCode?: number | null; portInUse?: boolean; installIncomplete?: boolean } = {}
  ): void {
    const failure = buildEngineFailure({
      message,
      logTail: this.output.tail(60),
      phase,
      exitCode: extra.exitCode,
      portInUse: extra.portInUse,
      installIncomplete: extra.installIncomplete,
      backupDir: this.opts.dirs.backupDir,
      logFile: this.opts.backendLogger.filePath,
    });
    this.emitStatus({ ...patch, state: 'error', pid: undefined, lastError: message, failure });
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

  /**
   * A packaged install must carry its own engine. Without it the shell used to run the bundled Python source on
   * whatever interpreter PATH offered, which on a customer's PC is either no Python at all or somebody else's
   * without our dependencies: one crashes on spawn, the other on import. Neither can be recovered from inside the
   * app, and the screen that followed told the owner to run the same installer again, which never had an engine in
   * it. So a packaged build refuses before spawning anything and says the installation is incomplete.
   */
  private incompleteInstallReason(spec: LaunchSpec): string | null {
    if (!this.opts.isPackaged || spec.kind === 'frozen') return null;
    return 'This installation is incomplete: PharmaCore was installed without its engine, so nothing was started. Your data was not opened or changed.';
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

  /** The first start of a NEW app version (right after an update) pays the one-time costs again:
   * fresh exe unpack, antivirus scan of the new binary, post-migration cache warm-up, and on a machine that just
   * installed there is no warm page cache at all. That start gets a wider budget than a normal one. */
  private static readonly FIRST_START_BUDGET_MS = 5 * 60_000;

  private engineVersionMarkerPath(): string {
    return path.join(this.opts.dirs.userData, 'engine-version.json');
  }

  private readEngineVersionMarker(): string | null {
    try {
      const raw = JSON.parse(fs.readFileSync(this.engineVersionMarkerPath(), 'utf-8')) as { version?: unknown };
      return typeof raw.version === 'string' ? raw.version : null;
    } catch {
      return null;
    }
  }

  private writeEngineVersionMarker(): void {
    try {
      atomicWriteJson(this.engineVersionMarkerPath(), { version: this.opts.appVersion });
    } catch (err: unknown) {
      this.opts.logger.warn(`could not save the engine version marker: ${err instanceof Error ? err.message : String(err)}`);
    }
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
    env: Record<string, string>,
    options: { force?: boolean } = {}
  ): Promise<{ ran: boolean; ok: boolean; code?: number }> {
    if (!options.force && !this.hasExistingDatabase(cfg)) {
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

      const onUpgradeOutput = (chunk: Buffer | string): void => {
        this.opts.backendLogger.writeRaw(chunk);
        this.output.push(chunk);
      };
      proc.stdout?.on('data', onUpgradeOutput);
      proc.stderr?.on('data', onUpgradeOutput);

      const timer = setTimeout(() => {
        if (!settled) {
          settled = true;
          this.opts.logger.warn(`safe_upgrade timed out after ${this.opts.upgradeTimeoutMs}ms`);
          try {
            proc.kill();
          } catch {
            // ignore
          }
          resolve({ ran: true, ok: false, code: -2 });
        }
      }, this.opts.upgradeTimeoutMs);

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

  /**
   * "Safe upgrade" button on the engine error screen: stop anything running, back up, migrate, and report.
   * The caller starts the engine again when it returns ok.
   */
  async upgradeNow(cfg: DesktopConfig): Promise<{ ok: boolean; code?: number; error?: string }> {
    if (cfg.mode !== 'local') return { ok: false, error: 'This PC is a LAN terminal: the server owns the database.' };
    await this.stop({ silentStatus: true });
    this.output.clear();
    const spec = this.resolveLaunchSpec(cfg);
    const env = this.buildEnv(cfg);
    const apiUrl = getActiveApiTarget(cfg);
    const incomplete = this.incompleteInstallReason(spec);
    if (incomplete) {
      this.opts.logger.error(incomplete);
      this.failWith('upgrade', incomplete, { apiUrl }, { installIncomplete: true });
      return { ok: false, error: incomplete };
    }
    this.emitStatus({ state: 'starting', mode: 'local', apiUrl, pid: undefined, restarts: 0, lastError: undefined, failure: undefined });
    const result = await this.runSafeUpgradeIfNeeded(cfg, spec, env, { force: true });
    if (result.ok) return { ok: true, code: result.code };
    const msg = `Database upgrade did not finish (code ${result.code ?? 'unknown'}). Your data was not changed.`;
    this.failWith('upgrade', msg, { apiUrl }, { exitCode: result.code });
    return { ok: false, code: result.code, error: msg };
  }

  async start(cfg: DesktopConfig, options: { resetRestarts?: boolean; healthAttempts?: number } = {}): Promise<void> {
    const resetRestarts = options.resetRestarts ?? true;
    await this.stop({ silentStatus: true });
    const generation = ++this.generation;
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
        failure: undefined,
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
      failure: undefined,
      phase: 'engine',
    });

    await this.launchLocalProcess(cfg, generation, options.healthAttempts);
  }

  /** True when a newer start() or a stop() replaced the run this launch belongs to. */
  private isSuperseded(generation: number): boolean {
    return this.stopping || generation !== this.generation;
  }

  private async launchLocalProcess(cfg: DesktopConfig, generation: number, healthAttempts?: number): Promise<void> {
    this.launching = true;
    try {
      await this.launchLocalProcessInner(cfg, generation, healthAttempts);
    } finally {
      this.launching = false;
    }
  }

  private async launchLocalProcessInner(cfg: DesktopConfig, generation: number, healthAttempts?: number): Promise<void> {
    this.output.clear();
    const spec = this.resolveLaunchSpec(cfg);
    const env = this.buildEnv(cfg);
    const localUrl = `http://127.0.0.1:${cfg.localPort}`;

    const incomplete = this.incompleteInstallReason(spec);
    if (incomplete) {
      this.opts.logger.error(incomplete);
      this.failWith('start', incomplete, { apiUrl: localUrl }, { installIncomplete: true });
      throw new Error(incomplete);
    }

    // Something already answers on our port: a second engine would die on bind, and the window would
    // talk to the wrong process. Say so instead of reporting a healthy engine that is not ours.
    const occupied = await this.opts.healthCheckFn(localUrl, 800);
    if (this.isSuperseded(generation)) return;
    if (occupied.ok) {
      const msg = `Port ${cfg.localPort} is already in use by another program or a previous PharmaCore engine. Close it or change the local port in Settings.`;
      this.opts.logger.error(msg);
      this.failWith('start', msg, { apiUrl: localUrl }, { portInUse: true });
      throw new PortInUseError(msg);
    }

    if (this.hasExistingDatabase(cfg)) this.emitStatus({ phase: 'upgrade' });
    const upgrade = await this.runSafeUpgradeIfNeeded(cfg, spec, env);
    if (this.isSuperseded(generation)) return;
    if (upgrade.ran && !upgrade.ok) {
      // The upgrade step exits 1 for a failed backup and for a stopped migration, and only the second one leaves a
      // backup behind. Promising one in both cases is a notice that disagrees with the disk.
      const backupFailed = /STOP: the backup failed/i.test(this.output.tail(200));
      const msg = backupFailed
        ? `The backup before the upgrade did not finish, so nothing was upgraded and the engine was not started. ` +
          `Your data was not changed and no new backup was taken. Details: ${this.opts.backendLogger.filePath}`
        : `Database upgrade did not finish (code ${upgrade.code ?? 'unknown'}), so the engine was not started to protect your data. ` +
          `Your data was not changed; the latest backup is in ${this.opts.dirs.backupDir}. Details: ${this.opts.backendLogger.filePath}`;
      this.opts.logger.error(msg);
      this.failWith('upgrade', msg, { apiUrl: localUrl }, { exitCode: upgrade.code });
      throw new UpgradeBlockedError(msg);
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
      this.failWith('start', `Failed to spawn backend: ${msg}`, { apiUrl: localUrl });
      throw new Error(msg);
    }

    this.proc = proc;

    const onOutput = (chunk: Buffer | string): void => {
      this.opts.backendLogger.writeRaw(chunk);
      this.output.push(chunk);
    };
    proc.stdout?.on('data', onOutput);
    proc.stderr?.on('data', onOutput);

    let spawnError: Error | null = null;
    proc.on('error', (err) => {
      spawnError = err;
      this.opts.logger.error(`Backend process error: ${err.message}`);
    });

    let exitedEarly = false;
    let earlyExitDetail = '';
    let earlyExitCode: number | null = null;
    proc.once('exit', (code, signal) => {
      exitedEarly = true;
      earlyExitCode = code;
      earlyExitDetail = `Backend exited with code ${String(code)}${signal ? ` (signal ${signal})` : ''}`;
      this.handleProcessExit(proc, code, signal);
    });

    // First engine start on a real PC includes the frozen exe unpack, antivirus scanning and the
    // initial schema build; the wizard passes a wider budget for it (healthAttempts).
    const firstOfVersion = this.readEngineVersionMarker() !== this.opts.appVersion;
    const wider = upgrade.ran || firstOfVersion;
    const interval = this.opts.healthPollIntervalMs;
    // An explicit per-call count (the setup wizard) is the whole budget; otherwise the configured budget applies,
    // and a first start of a version or a start right after an upgrade gets at least the wider first-start budget.
    const baseBudgetMs = this.explicitAttempts != null
      ? this.explicitAttempts * interval
      : this.opts.healthStartBudgetMs;
    const budgetMs = healthAttempts != null
      ? healthAttempts * interval
      : (wider ? Math.max(baseBudgetMs, SidecarManager.FIRST_START_BUDGET_MS) : baseBudgetMs);
    const maxAttempts = Math.max(1, Math.ceil(budgetMs / interval));
    const heartbeatEvery = Math.max(1, Math.round(START_HEARTBEAT_MS / interval));
    for (let attempt = 0; attempt < maxAttempts; attempt++) {
      if (this.isSuperseded(generation)) return;
      if (spawnError) {
        const msg = `Failed to start backend process: ${(spawnError as Error).message}`;
        this.failWith('start', msg, { apiUrl: localUrl });
        throw new Error(msg);
      }
      if (exitedEarly) {
        // let the last lines of output arrive before they are read for the failure screen
        await this.opts.sleepFn(50);
        this.failWith('start', earlyExitDetail, { apiUrl: localUrl }, { exitCode: earlyExitCode });
        throw new Error(`${earlyExitDetail}. Check logs at ${this.opts.backendLogger.filePath}`);
      }
      const check = await this.opts.healthCheckFn(localUrl, 800);
      if (this.isSuperseded(generation)) return;
      if (check.ok && !exitedEarly) {
        this.opts.logger.info(`Local backend healthy on ${localUrl} (pid=${proc.pid ?? 'n/a'})`);
        this.emitStatus({
          state: 'running',
          mode: 'local',
          apiUrl: localUrl,
          pid: proc.pid,
          lastError: undefined,
          failure: undefined,
          phase: undefined,
        });
        this.writeEngineVersionMarker();
        this.armStableTimer(generation);
        this.armWatchdog(generation, localUrl, proc);
        return;
      }
      if (attempt > 0 && attempt % heartbeatEvery === 0) {
        this.opts.logger.info(
          `Engine still starting on ${localUrl}: ${Math.round((attempt * interval) / 1000)}s elapsed, no answer on /api/health yet (pid=${proc.pid ?? 'n/a'})`
        );
      }
      await this.opts.sleepFn(interval);
    }

    const waitedSec = Math.round((maxAttempts * interval) / 1000);
    const timeoutMsg = `FastAPI local engine did not respond on ${localUrl}/api/health within ${waitedSec}s. Check logs at ${this.opts.backendLogger.filePath}`;
    this.opts.logger.error(timeoutMsg);
    this.failWith('start', timeoutMsg, { apiUrl: localUrl, pid: proc.pid });
    throw new Error(timeoutMsg);
  }

  /** After a stable stretch the crash counter starts over, so crashes weeks apart never add up to a permanent error. */
  private armStableTimer(generation: number): void {
    this.clearStableTimer();
    if (this.opts.stableAfterMs <= 0) return;
    this.stableTimer = setTimeout(() => {
      this.stableTimer = null;
      if (this.isSuperseded(generation) || this.status.state !== 'running') return;
      if (this.status.restarts > 0) {
        this.opts.logger.info('Engine stable; resetting crash counter');
        this.emitStatus({ restarts: 0 });
      }
    }, this.opts.stableAfterMs);
    this.stableTimer.unref?.();
  }

  /** Detects an engine that is alive but not answering (deadlock, frozen disk) and restarts it. */
  private armWatchdog(generation: number, localUrl: string, proc: ChildProcess): void {
    this.clearWatchdog();
    if (this.opts.watchdogIntervalMs <= 0) return;
    this.watchdogFailures = 0;
    this.watchdogTimer = setInterval(() => {
      if (this.watchdogBusy) return;
      if (this.isSuperseded(generation) || this.proc !== proc || this.status.state !== 'running') return;
      this.watchdogBusy = true;
      void this.opts
        .healthCheckFn(localUrl, 2000)
        .then(async (res) => {
          if (this.isSuperseded(generation) || this.proc !== proc) return;
          if (res.ok) {
            this.watchdogFailures = 0;
            return;
          }
          this.watchdogFailures += 1;
          this.opts.logger.warn(
            `Engine health probe failed (${this.watchdogFailures}/${this.opts.watchdogFailureThreshold}): ${res.detail ?? ''}`
          );
          if (this.watchdogFailures >= this.opts.watchdogFailureThreshold) {
            this.opts.logger.error('Engine is not responding; terminating it so the watchdog can restart it');
            this.clearWatchdog();
            await this.terminate(proc);
          }
        })
        .finally(() => {
          this.watchdogBusy = false;
        });
    }, this.opts.watchdogIntervalMs);
    this.watchdogTimer.unref?.();
  }

  private clearStableTimer(): void {
    if (this.stableTimer) {
      clearTimeout(this.stableTimer);
      this.stableTimer = null;
    }
  }

  private clearWatchdog(): void {
    if (this.watchdogTimer) {
      clearInterval(this.watchdogTimer);
      this.watchdogTimer = null;
    }
  }

  private handleProcessExit(exitedProc: ChildProcess, code: number | null, signal: NodeJS.Signals | null): void {
    // An exit from a process we already replaced or stopped is not a crash.
    if (this.proc !== exitedProc) return;
    this.proc = null;
    this.clearStableTimer();
    this.clearWatchdog();

    if (this.stopping || !this.currentConfig || this.currentConfig.mode !== 'local') return;
    // While a launch is polling for health it reports the early exit itself and the caller decides what to do.
    if (this.launching) return;

    const detail = `Backend process exited unexpectedly (code=${String(code)}, signal=${String(signal)})`;
    this.opts.logger.warn(detail);
    if (this.status.state !== 'running' && this.status.state !== 'restarting') return;
    this.scheduleRestart(detail);
  }

  /** The single place that decides between another attempt and giving up. */
  private scheduleRestart(reason: string): void {
    if (this.stopping || !this.currentConfig || this.currentConfig.mode !== 'local') return;
    if (this.restartTimer) return;

    if (this.status.restarts >= this.opts.maxRestarts) {
      const fatalMsg = `${reason}. Exceeded max automatic restarts (${this.opts.maxRestarts}).`;
      this.opts.logger.error(fatalMsg);
      this.failWith('running', fatalMsg, {});
      return;
    }

    const attemptIndex = this.status.restarts;
    const delayMs = this.opts.backoffMs[attemptIndex] ?? this.opts.backoffMs[this.opts.backoffMs.length - 1] ?? 6000;
    const nextRestarts = this.status.restarts + 1;
    this.opts.logger.warn(`Scheduling backend auto-restart #${nextRestarts} in ${delayMs}ms`);
    this.emitStatus({ state: 'restarting', pid: undefined, restarts: nextRestarts, lastError: reason });

    const cfgSnapshot = { ...this.currentConfig };
    const generation = this.generation;
    this.restartTimer = setTimeout(() => {
      this.restartTimer = null;
      if (this.isSuperseded(generation)) return;
      this.launchLocalProcess(cfgSnapshot, generation).catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : String(err);
        this.opts.logger.error(`Auto-restart #${nextRestarts} failed: ${msg}`);
        // Retrying cannot fix a blocked upgrade or an occupied port, and the user must see that message.
        if (err instanceof UpgradeBlockedError || err instanceof PortInUseError) return;
        this.scheduleRestart(msg);
      });
    }, delayMs);
  }

  /** Ask politely, then force. Resolves once the process is gone or the grace period ended. */
  private terminate(proc: ChildProcess): Promise<void> {
    if (proc.killed && proc.exitCode !== null) return Promise.resolve();
    return new Promise<void>((resolve) => {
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
            this.opts.spawnFn('taskkill', ['/pid', String(proc.pid), '/f', '/t'], { windowsHide: true });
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

  async stop(options: { silentStatus?: boolean } = {}): Promise<void> {
    this.stopping = true;
    this.generation += 1;
    if (this.restartTimer) {
      clearTimeout(this.restartTimer);
      this.restartTimer = null;
    }
    this.clearStableTimer();
    this.clearWatchdog();

    const proc = this.proc;
    this.proc = null;
    if (proc) {
      await this.terminate(proc);
    }

    if (!options.silentStatus) {
      this.emitStatus({ state: 'stopped', pid: undefined });
    }
  }
}
