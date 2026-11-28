import fs from 'node:fs';
import { ConfigStore } from '../config/store';
import { SidecarManager } from '../sidecar/manager';
import { decideWizard, SetupStateStore } from './firstRun';
import type { WindowManager } from '../window/windowManager';

export interface StartupDeps {
  configStore: ConfigStore;
  stateStore: SetupStateStore;
  sidecar: SidecarManager;
  windowManager: WindowManager;
  loopbackPort: number;
  isPackaged: boolean;
  env: NodeJS.ProcessEnv;
  log: (message: string) => void;
}

/**
 * Chooses what the window shows first: the setup wizard on a brand-new install, otherwise the splash while the
 * engine starts. An existing install is marked as set up so the wizard never appears for a running pharmacy.
 */
export async function startOrSetUp(deps: StartupDeps): Promise<'wizard' | 'app' | 'error'> {
  const { configStore, stateStore, windowManager, sidecar } = deps;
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
    return 'wizard';
  }
  if (decision.markDone) stateStore.markDone(decision.markDone);

  await windowManager.loadSplash(sidecar.getStatus());
  try {
    await sidecar.start(configStore.loadConfig());
    await windowManager.loadApp(deps.loopbackPort);
    return 'app';
  } catch (err: unknown) {
    deps.log(`Startup failed: ${err instanceof Error ? err.message : String(err)}`);
    windowManager.sendStatus(sidecar.getStatus());
    return 'error';
  }
}
