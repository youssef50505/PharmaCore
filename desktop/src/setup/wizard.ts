import fs from 'node:fs';
import path from 'node:path';
import { ConfigStore } from '../config/store';
import { parseServerUrl } from '../server/serverUrl';
import { resolveSqliteFilePath, SidecarManager } from '../sidecar/manager';
import { SetupCompleteInput, SetupCompleteResult, SetupState } from '../shared/types';
import type { WindowManager } from '../window/windowManager';
import { loadSqlite } from '../backup/sqliteBackup';
import { requestEngineJson } from './engineApi';
import { provisionOwner, readSetupToken, ProvisionResult } from './provision';
import { SetupStateStore } from './firstRun';

export interface WizardDeps {
  configStore: ConfigStore;
  sidecar: SidecarManager;
  windowManager: Pick<WindowManager, 'loadApp' | 'isShowingSplash'>;
  stateStore: SetupStateStore;
  getLoopbackPort: () => number;
  appVersion: string;
  isPackaged: boolean;
  provision?: (apiUrl: string, input: NonNullable<SetupCompleteInput['admin']>, backup: { enabled: boolean; intervalHours: number; keep: number }) => Promise<ProvisionResult>;
  /** Test hook: reads `GET /api/setup/state` from the engine. */
  requestState?: (apiUrl: string) => Promise<{ status: number; json: unknown }>;
  log?: { info: (m: string) => void; warn: (m: string) => void };
  /** Test hook: the folder probe writes and removes a file here. */
  fsImpl?: Pick<typeof fs, 'mkdirSync' | 'writeFileSync' | 'rmSync' | 'statfsSync'>;
}

/** Can files be created in this folder? A backup folder that rejects writes must be found out now, not at 3 AM. */
export function checkFolder(folder: string, fsImpl: WizardDeps['fsImpl'] = fs): { ok: boolean; error?: string; freeBytes?: number } {
  try {
    fsImpl!.mkdirSync(folder, { recursive: true });
    const probe = path.join(folder, `.pharmacore-write-test-${process.pid}-${Date.now()}`);
    fsImpl!.writeFileSync(probe, 'ok');
    fsImpl!.rmSync(probe, { force: true });
  } catch (err) {
    return { ok: false, error: (err as Error).message };
  }
  try {
    const stat = fsImpl!.statfsSync(folder);
    return { ok: true, freeBytes: Number(stat.bavail) * Number(stat.bsize) };
  } catch {
    return { ok: true };
  }
}

/** True when this PC's own database already holds accounts (a reinstall over existing data). */
export function hasExistingData(configStore: ConfigStore): boolean {
  const cfg = configStore.loadConfig();
  const file = resolveSqliteFilePath(cfg.databaseUrl, configStore.getUserDataDirs().dataDir);
  if (!file) return false;
  try {
    if (fs.statSync(file).size === 0) return false;
    const Database = loadSqlite();
    const db = new Database(file, { readOnly: true, timeout: 3000 });
    try {
      const row = db.prepare('SELECT COUNT(*) AS n FROM users').get() as { n: number | bigint };
      return Number(row.n) > 0;
    } finally {
      db.close();
    }
  } catch {
    return false;
  }
}

export function buildSetupState(deps: Pick<WizardDeps, 'configStore' | 'appVersion' | 'isPackaged'> & { stateStore?: SetupStateStore }): SetupState {
  const cfg = deps.configStore.loadConfig();
  const dirs = deps.configStore.getUserDataDirs();
  return {
    mode: cfg.mode,
    lanServerUrl: cfg.lanServerUrl,
    defaultBackupDir: deps.configStore.getDefaultBackupDir(),
    backupDir: dirs.backupDir,
    autoBackupEnabled: cfg.autoBackupEnabled,
    autoBackupIntervalHours: cfg.autoBackupIntervalHours,
    autoBackupKeep: cfg.autoBackupKeep,
    backupOnExit: cfg.backupOnExit,
    printerName: cfg.printerName,
    paperWidthMm: cfg.paperWidthMm,
    autoOpenCashDrawer: cfg.autoOpenCashDrawer,
    isPackaged: deps.isPackaged,
    version: deps.appVersion,
    hasExistingData: hasExistingData(deps.configStore),
    draft: deps.stateStore?.load()?.draft,
  };
}

/**
 * The wizard's "Finish" button: save settings, start the engine, create the owner account, remember that setup is
 * done, and open the app. Each step reports its own failure so the wizard can send the person back to the right
 * page. Nothing here prints or stores the password.
 */
export function createSetupRunner(deps: WizardDeps): (input: SetupCompleteInput) => Promise<SetupCompleteResult> {
  let busy = false;
  const provision = deps.provision ?? ((apiUrl, admin, backup) => provisionOwner(
    apiUrl, admin, backup, undefined,
    // the engine wrote its one-time code into its own data folder; this process started that engine, so it can read it
    readSetupToken(deps.configStore.getUserDataDirs().dataDir)
  ));

  return async (input) => {
    if (busy) return { ok: false, step: 'config', code: 'busy', error: 'Setup is already running.' };
    busy = true;
    try {
      if (input.mode === 'lan') {
        const parsed = parseServerUrl(input.lanServerUrl);
        if (!parsed.ok) return { ok: false, step: 'config', code: 'bad_server', error: parsed.reason ?? 'The server address is not valid.' };
      } else if (input.backup.dir !== '') {
        const probe = checkFolder(input.backup.dir, deps.fsImpl);
        if (!probe.ok) return { ok: false, step: 'backup', code: 'folder_unusable', error: probe.error };
      }

      const next = deps.configStore.saveConfig({
        mode: input.mode,
        ...(input.mode === 'lan' ? { lanServerUrl: parsed(input.lanServerUrl) } : {}),
        backupDir: input.mode === 'local' ? input.backup.dir : '',
        autoBackupEnabled: input.backup.enabled,
        autoBackupIntervalHours: input.backup.intervalHours,
        autoBackupKeep: input.backup.keep,
        backupOnExit: input.backup.onExit,
        printerName: input.printer.name,
        paperWidthMm: input.printer.paperWidthMm,
        silentPrint: input.printer.name !== '',
        autoOpenCashDrawer: input.printer.autoOpenCashDrawer,
      });
      deps.sidecar.setDirs(deps.configStore.getUserDataDirs());
      deps.stateStore.markStarted();

      try {
        // First-ever engine start: the frozen exe unpacks, antivirus scans it, and the schema is
        // built - 30 s is not always enough. Give the first start two minutes before failing.
        await deps.sidecar.start(next, { healthAttempts: 600 }); // 5 min at the 500 ms poll: a fresh install on a cold machine
      } catch (err: unknown) {
        deps.log?.warn(`Setup: engine did not start: ${err instanceof Error ? err.message : String(err)}`);
        return {
          ok: false,
          step: 'engine',
          code: 'engine_failed',
          error: err instanceof Error ? err.message : String(err),
          failure: deps.sidecar.getStatus().failure,
        };
      }

      if (input.mode === 'local') {
        const status = deps.sidecar.getStatus();
        if (input.admin) {
          const made = await provision(status.apiUrl, input.admin, {
            enabled: input.backup.enabled,
            intervalHours: input.backup.intervalHours,
            keep: input.backup.keep,
          });
          if (!made.ok) return { ok: false, step: 'account', code: made.code, error: made.error };
          if (made.code === 'backup_setting_failed') deps.log?.warn(`Setup: ${made.error ?? 'engine backup setting was not saved'}`);
        } else {
          const owner = await ownerAccountCheck(status.apiUrl, deps.requestState);
          if (owner.state === 'unreadable') {
            // Fail closed: finishing setup with no owner account leaves the pharmacy with nobody who can
            // approve discounts or change settings, and nothing would say so.
            deps.log?.warn(`Setup: could not read the engine setup state: ${owner.reason}`);
            return {
              ok: false,
              step: 'account',
              code: 'owner_check_failed',
              error:
                `تعذر التأكد من وجود حساب مالك على المحرك (${owner.reason}). لم يتم إنهاء الإعداد؛ اضغط "إنهاء" للمحاولة مرة أخرى. / ` +
                `Could not confirm whether this pharmacy already has an owner account (${owner.reason}). Setup was not finished; press Finish to retry.`,
            };
          }
          if (owner.state === 'required') {
            return { ok: false, step: 'account', code: 'admin_required', error: 'An owner account is required for a new pharmacy.' };
          }
        }
      }

      deps.stateStore.markDone('wizard', input.mode);
      deps.log?.info(`First-run setup finished (${input.mode})`);
      const port = deps.getLoopbackPort();
      if (port > 0) await deps.windowManager.loadApp(port);
      return { ok: true };
    } catch (err: unknown) {
      return { ok: false, step: 'finish', error: err instanceof Error ? err.message : String(err) };
    } finally {
      busy = false;
    }
  };
}

function parsed(url: string): string {
  const p = parseServerUrl(url);
  return p.ok ? p.origin : url;
}

/** Whether this database still needs its first owner account, or that the engine could not say. */
type OwnerAccountCheck = { state: 'required' | 'not_required' } | { state: 'unreadable'; reason: string };

async function ownerAccountCheck(apiUrl: string, requestState?: WizardDeps['requestState']): Promise<OwnerAccountCheck> {
  let res: { status: number; json: unknown };
  try {
    res = await (requestState ?? ((url) => requestEngineJson(url, 'GET', '/api/setup/state')))(apiUrl);
  } catch (err: unknown) {
    return { state: 'unreadable', reason: err instanceof Error ? err.message : String(err) };
  }
  if (res.status !== 200) return { state: 'unreadable', reason: `engine answered ${res.status}` };
  const needs = (res.json as { needs_setup?: unknown } | null)?.needs_setup;
  if (typeof needs !== 'boolean') return { state: 'unreadable', reason: 'the engine state had no needs_setup flag' };
  return { state: needs ? 'required' : 'not_required' };
}
