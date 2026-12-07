import path from 'node:path';
import { app, Notification } from 'electron';
import { BackupScheduler } from './backup/scheduler';
import { exportBackupToDisk } from './backup/localBackup';
import { createLanGate, followEngineStatus } from './lifecycle/lanMonitor';
import { createShutdown } from './lifecycle/shutdown';
import { createEngineAlertHandler } from './window/notifier';
import { ConfigStore, getActiveApiTarget } from './config/store';
import { buildTestReceiptHtml, openCashDrawer, printReceiptHtml } from './hardware/printer';
import { createGuardedSenderChecks } from './ipc/senders';
import { registerIpcHandlers } from './ipc/handlers';
import { RotatingFileLogger, resolveLogFilePath } from './logging/logger';
import { installSecurityPolicy } from './security/install';
import { maybeStartMemoryTrace } from './diagnostics/memtrace';
import { installSoakNavStdin } from './diagnostics/soakNavStdin';
import { LoopbackServer } from './server/loopback';
import { ServerMonitor } from './server/serverMonitor';
import { SetupStateStore } from './setup/firstRun';
import { startOrSetUp } from './setup/startup';
import { createSetupRunner } from './setup/wizard';
import { SidecarManager } from './sidecar/manager';
import { DEFAULT_UPDATE_FEED_URL, DesktopUpdater } from './updater/autoUpdater';
import { createUpdateInstaller } from './updater/wire';
import { startUpdateWatcher } from './updater/watcher';
import { setupApplicationMenu } from './window/menu';
import { TrayManager } from './window/tray';
import { installErrorReporting } from './monitoring/install';
import { WindowManager } from './window/windowManager';

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  let isQuitting = false;
  let windowManager: WindowManager | null = null;
  let sidecar: SidecarManager | null = null;
  let loopback: LoopbackServer | null = null;
  let tray: TrayManager | null = null;
  let serverMonitor: ServerMonitor | null = null;
  let backups: BackupScheduler | null = null;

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
    configStore.loadConfig((message) => desktopLogger.warn(message));
    await installErrorReporting({ version: appVersion, proc: process, logger: desktopLogger });
    desktopLogger.info(`Starting PharmaCore ERP Desktop v${appVersion} (packaged=${app.isPackaged})`);
    maybeStartMemoryTrace((m) => desktopLogger.info(m));
    installSoakNavStdin((p) => windowManager?.navigate(p), (m) => desktopLogger.info(m));
    const trust = { getLoopbackPort: () => loopback?.port ?? 0, assetsDir };
    installSecurityPolicy(app, trust, (m) => desktopLogger.warn(m));

    const updater = new DesktopUpdater({ defaultFeedUrl: DEFAULT_UPDATE_FEED_URL });
    sidecar = new SidecarManager({ isPackaged: app.isPackaged, resourcesPath: process.resourcesPath, repoRoot, appVersion, dirs, secretKey, logger: desktopLogger, backendLogger });
    // Watches the LAN server only while this PC is a terminal; the proxy answers fast when it is down.
    serverMonitor = createLanGate({ getTarget: () => getActiveApiTarget(configStore.loadConfig()), appVersion, getWindow: () => windowManager, getLoopbackPort: () => trust.getLoopbackPort() });
    loopback = new LoopbackServer({
      monitor: serverMonitor,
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
        if (windowManager?.isShowingSplash && (loopback?.port ?? 0) > 0) await windowManager.loadApp(loopback!.port);
        return { ok: true };
      } catch (err: unknown) {
        const error = err instanceof Error ? err.message : String(err);
        desktopLogger.error(`Restart failed: ${error}`);
        return { ok: false, error };
      }
    };

    tray = new TrayManager({
      iconPath: path.join(assetsDir, 'tray.png'),
      getDirs: () => configStore.getUserDataDirs(),
      onOpenWindow: () => windowManager?.showAndFocus(),
      onNavigatePos: () => windowManager?.navigate('pos'),
      onRestartEngine: () => { void restartEngine(); },
      onQuit: quitApp,
    });
    tray.init();

    windowManager = new WindowManager({
      appVersion,
      configStore,
      preloadPath: path.join(__dirname, 'preload.js'),
      assetsDir,
      isQuitting: () => isQuitting,
      hasTray: () => Boolean(tray?.active),
      log: (m) => desktopLogger.error(m),
    });

    backups = new BackupScheduler({
      getConfig: () => configStore.loadConfig(),
      getDirs: () => configStore.getUserDataDirs(),
      getDefaultBackupDir: () => configStore.getDefaultBackupDir(),
      log: desktopLogger,
      onProblem: (body) => {
        if (Notification.isSupported()) new Notification({ title: 'PharmaCore: النسخ الاحتياطي / Backup', body }).show();
      },
    });

    const followMonitor = followEngineStatus(serverMonitor);
    const onEngineAlert = createEngineAlertHandler(() => windowManager?.showAndFocus());
    sidecar.onStatusChange((status) => {
      followMonitor(status);
      onEngineAlert(status);
      // An understood failure gets its own page with the cause and the next step; the splash only spins.
      if (status.state === 'error' && status.failure && windowManager?.isShowingSplash && !/(engine-error|setup-wizard)\.html$/.test(windowManager.currentUrl)) {
        void windowManager.loadEngineError();
      }
      windowManager?.sendStatus(status);
      tray?.updateStatus(status);
    });

    const stateStore = new SetupStateStore(dirs.userData);
    const senders = createGuardedSenderChecks(trust);
    const updateInstaller = createUpdateInstaller({ configStore, getWindowManager: () => windowManager, backupNow: () => backups!.runNow('manual'), log: (m) => desktopLogger.warn(m) });
    registerIpcHandlers({
      configStore, sidecar, windowManager, updater, updateInstaller, getLoopbackPort: trust.getLoopbackPort, appVersion,
      isTrustedSender: senders.app, isWizardSender: senders.wizard, backupScheduler: backups,
      runSetup: createSetupRunner({ configStore, sidecar, windowManager, stateStore, getLoopbackPort: trust.getLoopbackPort, appVersion, isPackaged: app.isPackaged, log: desktopLogger }),
      isPackaged: app.isPackaged, log: (m) => desktopLogger.warn(m),
    });

    // One quiet look at the feed after the app is usable, then every few hours. It never downloads or restarts.
    startUpdateWatcher({
      installer: updateInstaller, log: (m) => desktopLogger.warn(m),
      onAvailable: (v) => { if (Notification.isSupported()) new Notification({ title: 'PharmaCore: تحديث جديد / Update available', body: `v${v}` }).show(); },
    });

    setupApplicationMenu({
      getDirs: () => configStore.getUserDataDirs(),
      getStatus: () => sidecar!.getStatus(),
      onNavigate: (page) => windowManager?.navigate(page),
      onExportBackup: () => exportBackupToDisk({ backupDir: configStore.getUserDataDirs().backupDir, parentWindow: windowManager?.window }),
      onBackupNow: () => backups!.runNow('manual'),
      allowDevTools: !app.isPackaged,
      onPrintTestReceipt: () => {
        const cfg = configStore.loadConfig();
        return printReceiptHtml(buildTestReceiptHtml(cfg.paperWidthMm, appVersion), { openDrawer: false }, cfg);
      },
      onOpenCashDrawer: () => openCashDrawer(configStore.loadConfig().printerName || undefined),
      onRestartEngine: restartEngine,
      onCheckUpdates: () => updater.checkForUpdates(appVersion, configStore.loadConfig().updateFeedUrl),
      onQuit: quitApp,
    });

    const port = await loopback.start();
    desktopLogger.info(`Loopback server listening on http://127.0.0.1:${port}`);
    backups.start();
    await startOrSetUp({
      configStore, stateStore, sidecar, windowManager, loopbackPort: port, isPackaged: app.isPackaged, env: process.env, serverGate: serverMonitor,
      log: (m) => desktopLogger.info(m),
    });
  });

  const shutdown = createShutdown({
    timeoutMs: 30_000,
    steps: [
      { name: 'backup-timer', run: () => backups?.stop() },
      { name: 'monitor', run: () => serverMonitor?.stop() },
      { name: 'engine', run: () => sidecar?.stop() },
      // after the engine has stopped, so the copy is taken with nothing writing
      { name: 'exit-backup', run: async () => void (await backups?.runOnExit()) },
      { name: 'loopback', run: () => loopback?.stop() },
      { name: 'tray', run: () => tray?.destroy() },
    ],
    onError: (step, err) => console.error(`Shutdown step ${step} failed:`, err),
  });

  // Electron ignores async before-quit work: cancel the first quit, finish the shutdown, then quit again.
  app.on('before-quit', (event) => {
    isQuitting = true;
    if (shutdown.done) return;
    event.preventDefault();
    void shutdown.run().then(() => app.quit());
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin' && isQuitting) app.quit();
  });
}
