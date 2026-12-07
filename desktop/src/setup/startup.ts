import fs from 'node:fs';
import { ConfigStore } from '../config/store';
import { SidecarManager } from '../sidecar/manager';
import { StartupTiming } from '../logging/startupTiming';
import { decideWizard, SetupStateStore } from './firstRun';
import type { WindowManager } from '../window/windowManager';

/** The one thing startup needs from the LAN server monitor: a fresh verdict before the selling screen opens. */
export interface StartupVersionGate {
  checkNow(): Promise<{ state: string; serverVersion: string | null; clientVersion: string }>;
}

export interface StartupDeps {
  configStore: ConfigStore;
  stateStore: SetupStateStore;
  sidecar: SidecarManager;
  windowManager: WindowManager;
  loopbackPort: number;
  isPackaged: boolean;
  env: NodeJS.ProcessEnv;
  log: (message: string) => void;
  /** LAN terminals only: when present, the version check runs before any selling screen is shown. */
  serverGate?: StartupVersionGate;
}

/**
 * Chooses what the window shows first: the setup wizard on a brand-new install, otherwise the splash while the
 * engine starts. An existing install is marked as set up so the wizard never appears for a running pharmacy.
 */
export async function startOrSetUp(deps: StartupDeps): Promise<'wizard' | 'app' | 'error' | 'version-mismatch'> {
  const { configStore, stateStore, windowManager, sidecar } = deps;
  const timing = new StartupTiming();
  const dirs = configStore.getUserDataDirs();
  const decision = decideWizard({
    isPackaged: deps.isPackaged,
    env: deps.env,
    state: stateStore.load(),
    configExists: fs.existsSync(configStore.getConfigPath()),
    databaseExists: fs.existsSync(`${dirs.dataDir}/pharmacore.db`),
  });
  if (decision.run) {
    deps.log('First run: showing the setup wizard');
    await windowManager.loadWizard();
    timing.mark('wizard');
    deps.log(`Startup timing: ${timing.summary()}`);
    return 'wizard';
  }
  if (decision.markDone) stateStore.markDone(decision.markDone);

  await windowManager.loadSplash(sidecar.getStatus());
  timing.mark('splash');
  try {
    const cfg = configStore.loadConfig();
    await sidecar.start(cfg);
    timing.mark('engine');
    // One version check at connect, before any selling screen: a terminal on another build must not open the POS
    // and discover it at the first sale (a 422 on a field the server started requiring).
    if (deps.serverGate && cfg.mode === 'lan') {
      const snap = await deps.serverGate.checkNow();
      if (snap.state === 'version_mismatch') {
        deps.log(`Startup refused: server ${snap.serverVersion ?? 'declares no version'}, app ${snap.clientVersion}`);
        await windowManager.loadVersionMismatch(snap.serverVersion, snap.clientVersion);
        timing.mark('version-mismatch');
        deps.log(`Startup timing: ${timing.summary()}`);
        return 'version-mismatch';
      }
    }
    await windowManager.loadApp(deps.loopbackPort);
    timing.mark('app');
    deps.log(`Startup timing: ${timing.summary()}`);
    return 'app';
  } catch (err: unknown) {
    deps.log(`Startup failed: ${err instanceof Error ? err.message : String(err)}`);
    timing.mark('engine-failed');
    deps.log(`Startup timing: ${timing.summary()}`);
    windowManager.sendStatus(sidecar.getStatus());
    return 'error';
  }
}
