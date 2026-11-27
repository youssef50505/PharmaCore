import path from 'node:path';
import { app } from 'electron';
import { exportBackupToDisk } from './backup/localBackup';
import { ConfigStore, getActiveApiTarget } from './config/store';
import { buildTestReceiptHtml, openCashDrawer, printReceiptHtml } from './hardware/printer';
import { registerIpcHandlers } from './ipc/handlers';
import { RotatingFileLogger, resolveLogFilePath } from './logging/logger';
import { LoopbackServer } from './server/loopback';
import { SidecarManager } from './sidecar/manager';
import { DEFAULT_UPDATE_FEED_URL, DesktopUpdater } from './updater/autoUpdater';
import { setupApplicationMenu } from './window/menu';
import { TrayManager } from './window/tray';
import { WindowManager } from './window/windowManager';

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  let isQuitting = false;
  let windowManager: WindowManager | null = null;
  let sidecar: SidecarManager | null = null;
  let loopback: LoopbackServer | null = null;
  let tray: TrayManager | null = null;

  app.on('second-instance', () => windowManager?.showAndFocus());

  app.whenReady().then(async () => {
    const configStore = new ConfigStore(app.getPath('userData'));
    const dirs = configStore.getUserDataDirs();
    const secretKey = configStore.ensureSecretKey(dirs.dataDir);
    const assetsDir = path.resolve(__dirname, '..', 'assets');
    const repoRoot = path.resolve(__dirname, '..', '..');
    const frontendDist = app.isPackaged ? path.join(process.resourcesPath, 'frontend') : path.join(repoRoot, 'frontend', 'dist');
    const appVersion = app.getVersion();

    const desktopLogger = new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') });
    const backendLogger = new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') });
    desktopLogger.info(`Starting PharmaCore ERP Desktop v${appVersion} (packaged=${app.isPackaged})`);

    const updater = new DesktopUpdater({ defaultFeedUrl: DEFAULT_UPDATE_FEED_URL });
    sidecar = new SidecarManager({
      isPackaged: app.isPackaged,
      resourcesPath: process.resourcesPath,
      repoRoot,
      appVersion,
      dirs,
      secretKey,
      logger: desktopLogger,
      backendLogger,
    });

    loopback = new LoopbackServer({
      frontendDist,
      getApiTarget: () => getActiveApiTarget(configStore.loadConfig()),
      onError: (err) => desktopLogger.error(`Loopback server error: ${err.message}`),
    });

    const quitApp = () => {
      isQuitting = true;
      app.quit();
    };
    const restartEngine = async () => {
      try {
        await sidecar!.start(configStore.loadConfig());
        return { ok: true };
      } catch (err: unknown) {
        const error = err instanceof Error ? err.message : String(err);
        desktopLogger.error(`Restart failed: ${error}`);
        return { ok: false, error };
      }
    };

    tray = new TrayManager({
      iconPath: path.join(assetsDir, 'tray.png'),
      getDirs: () => dirs,
      onOpenWindow: () => windowManager?.showAndFocus(),
      onNavigatePos: () => windowManager?.navigate('pos'),
      onRestartEngine: () => { void restartEngine(); },
      onQuit: quitApp,
    });
    tray.init();

    windowManager = new WindowManager({
      configStore,
      preloadPath: path.join(__dirname, 'preload.js'),
      assetsDir,
      isQuitting: () => isQuitting,
      hasTray: () => Boolean(tray?.active),
    });

    sidecar.onStatusChange((status) => {
      windowManager?.sendStatus(status);
      tray?.updateStatus(status);
    });

    registerIpcHandlers({ configStore, sidecar, windowManager, updater, getLoopbackPort: () => loopback?.port ?? 0, appVersion });

    setupApplicationMenu({
      getDirs: () => dirs,
      getStatus: () => sidecar!.getStatus(),
      onNavigate: (page) => windowManager?.navigate(page),
      onExportBackup: () => exportBackupToDisk({ backupDir: dirs.backupDir, parentWindow: windowManager?.window }),
      onPrintTestReceipt: () => {
        const cfg = configStore.loadConfig();
        return printReceiptHtml(buildTestReceiptHtml(cfg.paperWidthMm, appVersion), { openDrawer: false }, cfg);
      },
      onOpenCashDrawer: () => openCashDrawer(configStore.loadConfig().printerName || undefined),
      onRestartEngine: restartEngine,
      onCheckUpdates: () => updater.checkForUpdates(appVersion, configStore.loadConfig().updateFeedUrl),
      onQuit: quitApp,
    });

    await windowManager.loadSplash(sidecar.getStatus());
    const port = await loopback.start();
    desktopLogger.info(`Loopback server listening on http://127.0.0.1:${port}`);

    try {
      await sidecar.start(configStore.loadConfig());
      await windowManager.loadApp(port);
    } catch (err: unknown) {
      desktopLogger.error(`Startup failed: ${err instanceof Error ? err.message : String(err)}`);
      windowManager.sendStatus(sidecar.getStatus());
    }
  });

  app.on('before-quit', async () => {
    isQuitting = true;
    await sidecar?.stop();
    await loopback?.stop();
    tray?.destroy();
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin' && isQuitting) app.quit();
  });
}
