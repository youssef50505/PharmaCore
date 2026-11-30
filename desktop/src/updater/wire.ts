import { app } from 'electron';
import { autoUpdater } from 'electron-updater';
import { ConfigStore } from '../config/store';
import { WindowManager } from '../window/windowManager';
import { UpdateInstaller, UpdaterLike } from './installer';

/** Builds the in-app updater on top of electron-updater (the only file that imports it, so the rest stays testable). */
export function createUpdateInstaller(deps: {
  configStore: ConfigStore;
  getWindowManager: () => WindowManager | null;
  backupNow: () => Promise<unknown>;
  log: (message: string) => void;
}): UpdateInstaller {
  return new UpdateInstaller({
    updater: autoUpdater as unknown as UpdaterLike,
    currentVersion: app.getVersion(),
    isPackaged: app.isPackaged,
    getFeedUrl: () => deps.configStore.loadConfig().updateFeedUrl,
    beforeInstall: deps.backupNow,
    onState: (state) => deps.getWindowManager()?.sendUpdateState(state),
    log: deps.log,
  });
}
