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
  /** LAN terminals only: when present, one version check runs at connect for the log and the till's state. */
  serverGate?: StartupVersionGate;
}

/**
 * Chooses what the window shows first: the setup wizard on a brand-new install, otherwise the splash while the
 * engine starts. An existing install is marked as set up so the wizard never appears for a running pharmacy.
 */
export async function startOrSetUp(deps: StartupDeps): Promise<'wizard' | 'app' | 'error'> {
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
    // One version check at connect, for the log and for the state the till reads. It never closes the app: a
    // terminal on another `major.minor` keeps settings, reports and support reachable, and only its writes to the
    // till are refused (server/loopback.ts). A shop must not lose the app over a version number.
    if (deps.serverGate && cfg.mode === 'lan') {
      const snap = await deps.serverGate.checkNow();
      deps.log(`Startup version check: ${snap.state} (server ${snap.serverVersion ?? 'declares no version'}, app ${snap.clientVersion})`);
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
