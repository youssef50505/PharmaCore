import { dialog, ipcMain, shell } from 'electron';
import { exportBackupToDisk, listLocalBackups } from '../backup/localBackup';
import { saveDiagnosticsToDisk } from '../diagnostics/shareDiagnostics';
import { BackupScheduler } from '../backup/scheduler';
import { ConfigStore } from '../config/store';
import {
  buildCalibrationSlipEscPos,
  buildCalibrationSlipHtml,
  loadCalibration,
  saveCalibration,
} from '../hardware/calibration';
import {
  buildTestReceiptHtml,
  listPrinters,
  openCashDrawer,
  printRawEscPos,
  printReceiptHtml,
  printSilent,
} from '../hardware/printer';
import { diagnoseWedge } from '../hardware/scanner';
import { ScannerCapture } from '../hardware/scannerCapture';
import { readLogTail } from '../logging/logger';
import { IPC_CHANNELS } from '../shared/channels';
import {
  DesktopConfig,
  DesktopPrinterCalibration,
  DesktopReceiptMargins,
  DesktopScannerSample,
} from '../shared/types';
import { discoverLanServers } from '../server/discovery';
import { httpHealthCheck } from '../sidecar/health';
import { SidecarManager } from '../sidecar/manager';
import { DesktopUpdater } from '../updater/autoUpdater';
import type { UpdateInstaller } from '../updater/installer';
import { buildSetupState, checkFolder } from '../setup/wizard';
import { SetupStateStore } from '../setup/firstRun';
import { createGuardedHandle, SenderCheck } from './guard';
import * as v from './validators';
import { WindowManager } from '../window/windowManager';

export interface IpcHandlerDeps {
  configStore: ConfigStore;
  sidecar: SidecarManager;
  windowManager: WindowManager;
  updater: DesktopUpdater;
  /** In-app download and install; absent in tests that do not exercise updates. */
  updateInstaller?: UpdateInstaller;
  getLoopbackPort: () => number;
  appVersion: string;
  /** Injected for tests; defaults to the real scanner capture bound to the main window. */
  scannerCapture?: ScannerCapture;
  /** Who may call. Production passes the check built from the loopback port and the assets folder. */
  isTrustedSender: SenderCheck;
  /** Only the local setup wizard may call the setup channels. */
  isWizardSender: SenderCheck;
  backupScheduler: BackupScheduler;
  runSetup: (input: import('../shared/types').SetupCompleteInput) => Promise<import('../shared/types').SetupCompleteResult>;
  isPackaged: boolean;
  /** Test hook for the folder picker. */
  pickFolderFn?: () => Promise<string | null>;
  log?: (message: string) => void;
}

export function registerIpcHandlers(deps: IpcHandlerDeps): void {
  const { configStore, sidecar, windowManager, updater, getLoopbackPort, appVersion } = deps;
  const handle = createGuardedHandle(ipcMain, deps.isTrustedSender, deps.log);
  const wizardHandle = createGuardedHandle(ipcMain, deps.isWizardSender, deps.log);
  const userDataDir = (): string => configStore.getUserDataDirs().userData;

  // The calibration profile stores the operator's measured gutters; paper width stays
  // in desktop-config.json so there is exactly one source of truth for it.
  const calibrationFor = (cfg: DesktopConfig): DesktopPrinterCalibration => {
    const loaded = loadCalibration(userDataDir());
    return { ...loaded.calibration, paperWidthMm: cfg.paperWidthMm };
  };

  const capture =
    deps.scannerCapture ??
    new ScannerCapture(
      {
        on: (event, listener) => windowManager.window?.webContents.on(event as never, listener as never),
        removeListener: (event, listener) =>
          windowManager.window?.webContents.removeListener(event as never, listener as never),
        send: (channel, payload) => windowManager.window?.webContents.send(channel, payload),
        isDestroyed: () => !windowManager.window || windowManager.window.isDestroyed(),
      },
      { channel: IPC_CHANNELS.SCANNER_SCAN }
    );

  handle(IPC_CHANNELS.GET_CONFIG, () => configStore.loadConfig());

  handle(IPC_CHANNELS.SAVE_CONFIG, async (_event, rawPatch: unknown) => {
    let patch: Partial<DesktopConfig>;
    try {
      patch = v.validateConfigPatch(rawPatch);
    } catch (err) {
      // A value the operator can fix comes back as a code plus its parameters: the panel words the sentence in both
      // languages and the English stays in this log. Anything without a code is a bug and keeps throwing.
      if (err instanceof v.InvalidIpcArgument && err.code) {
        deps.log?.(`save-config refused (${err.code}): ${err.message}`);
        return { ok: false, code: err.code, params: err.params, message: err.message };
      }
      throw err;
    }
    const prev = configStore.loadConfig();
    const next = configStore.saveConfig(patch);
    sidecar.setDirs(configStore.getUserDataDirs());

    const localRestartNeeded =
      next.mode === 'local' &&
      (prev.mode !== 'local' ||
        prev.localPort !== next.localPort ||
        prev.databaseUrl !== next.databaseUrl ||
        prev.backupDir !== next.backupDir);

    if (localRestartNeeded) {
      await sidecar.start(next);
    } else if (next.mode === 'lan' && (prev.mode !== 'lan' || prev.lanServerUrl !== next.lanServerUrl)) {
      await sidecar.start(next);
    }

    if (windowManager.isShowingSplash && getLoopbackPort() > 0) {
      const status = sidecar.getStatus();
      if (status.state === 'running' || status.state === 'lan') {
        await windowManager.loadApp(getLoopbackPort());
      }
    }

    return { ok: true, config: next };
  });

  handle(IPC_CHANNELS.GET_STATUS, () => sidecar.getStatus());

  handle(IPC_CHANNELS.LIST_PRINTERS, async () => {
    return listPrinters(windowManager.window?.webContents, configStore.loadConfig().printerName);
  });

  handle(
    IPC_CHANNELS.PRINT_SILENT,
    async (_event, rawOpts?: unknown) => {
      const opts = v.validatePrintOptions(rawOpts);
      const cfg = configStore.loadConfig();
      return printSilent(windowManager.window?.webContents, { deviceName: opts.deviceName, copies: opts.copies }, cfg.printerName);
    }
  );

  handle(
    IPC_CHANNELS.PRINT_RECEIPT_HTML,
    async (_event, rawHtml: unknown, rawOpts?: unknown) => {
      const html = v.validateReceiptHtml(rawHtml);
      const opts: { deviceName?: string; copies?: number; paperWidthMm?: 80 | 58; openDrawer?: boolean; margins?: Partial<DesktopReceiptMargins> } =
        v.validatePrintOptions(rawOpts);
      const cfg = configStore.loadConfig();
      const calibration = calibrationFor(cfg);
      return printReceiptHtml(html, { ...(opts || {}), margins: opts?.margins ?? calibration.margins }, cfg);
    }
  );

  handle(
    IPC_CHANNELS.PRINT_TEST_RECEIPT,
    async (_event, rawOpts?: unknown) => {
      const opts = v.validatePrintOptions(rawOpts);
      const cfg = configStore.loadConfig();
      const widthMm: 80 | 58 =
        opts?.paperWidthMm === 58
          ? 58
          : opts?.paperWidthMm === 80
            ? 80
            : cfg.paperWidthMm;
      const html = buildTestReceiptHtml(widthMm, appVersion);
      return printReceiptHtml(
        html,
        {
          deviceName: opts?.deviceName || cfg.printerName || undefined,
          paperWidthMm: widthMm,
          openDrawer: false,
        },
        cfg
      );
    }
  );

  handle(IPC_CHANNELS.OPEN_CASH_DRAWER, async (_event, rawDeviceName?: unknown) => {
    const deviceName = v.validateDeviceName(rawDeviceName);
    const cfg = configStore.loadConfig();
    return openCashDrawer(deviceName || cfg.printerName || undefined);
  });

  handle(IPC_CHANNELS.OPEN_PATH, async (_event, rawTarget: unknown) => {
    const target = v.validateOpenTarget(rawTarget);
    const dirs = configStore.getUserDataDirs();
    const map: Record<'backups' | 'logs' | 'data', string> = {
      backups: dirs.backupDir,
      logs: dirs.logDir,
      data: dirs.dataDir,
    };
    const err = await shell.openPath(map[target] || dirs.backupDir);
    return err ? { ok: false, error: err } : { ok: true };
  });

  handle(
    IPC_CHANNELS.GET_LOGS,
    async (_event, rawTarget: unknown, rawLines?: unknown) => {
      const { target, lines } = v.validateLogsArgs(rawTarget, rawLines);
      const dirs = configStore.getUserDataDirs();
      return readLogTail(dirs.logDir, target, lines);
    }
  );

  handle(IPC_CHANNELS.LIST_LOCAL_BACKUPS, async () => {
    const dirs = configStore.getUserDataDirs();
    return listLocalBackups(dirs.backupDir);
  });

  handle(IPC_CHANNELS.EXPORT_BACKUP_TO_DISK, async (_event, rawFilename?: unknown) => {
    const filename = v.validateBackupFilename(rawFilename);
    const dirs = configStore.getUserDataDirs();
    return exportBackupToDisk({
      backupDir: dirs.backupDir,
      filename,
      parentWindow: windowManager.window,
    });
  });

  handle(IPC_CHANNELS.SAVE_DIAGNOSTICS_TO_DISK, async (_event, rawJson?: unknown, rawName?: unknown) => {
    if (typeof rawJson !== 'string' || !rawJson.trim().startsWith('{')) {
      return { ok: false, error: 'Invalid diagnostics bundle' };
    }
    if (rawName !== undefined && typeof rawName !== 'string') {
      return { ok: false, error: 'Invalid file name' };
    }
    return saveDiagnosticsToDisk({
      json: rawJson,
      suggestedName: rawName,
      parentWindow: windowManager.window,
    });
  });

  handle(IPC_CHANNELS.CHECK_CONNECTION, async (_event, rawServerUrl: unknown) => {
    const serverUrl = v.validateServerUrlArg(rawServerUrl);
    const res = await httpHealthCheck(serverUrl, 5000);
    return { ok: res.ok, latencyMs: res.latencyMs, detail: res.detail };
  });

  handle(IPC_CHANNELS.DISCOVER_LAN_SERVERS, async (_event, rawPort?: unknown) => {
    return discoverLanServers(v.validatePortArg(rawPort));
  });

  handle(IPC_CHANNELS.RESTART_BACKEND, async () => {
    try {
      const cfg = configStore.loadConfig();
      await sidecar.start(cfg);
      if (windowManager.isShowingSplash && getLoopbackPort() > 0) {
        const status = sidecar.getStatus();
        if (status.state === 'running' || status.state === 'lan') {
          await windowManager.loadApp(getLoopbackPort());
        }
      }
      return { ok: true };
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to start backend';
      return { ok: false, error: msg };
    }
  });

  handle(IPC_CHANNELS.CHECK_FOR_UPDATES, async () => {
    const cfg = configStore.loadConfig();
    return updater.checkForUpdates(appVersion, cfg.updateFeedUrl);
  });

  const noInstaller = { state: 'error' as const, currentVersion: appVersion, error: 'Updates are not available' };
  handle(IPC_CHANNELS.UPDATE_GET_STATE, () => deps.updateInstaller?.getState() ?? noInstaller);
  handle(IPC_CHANNELS.UPDATE_CHECK, () => deps.updateInstaller?.check() ?? noInstaller);
  handle(IPC_CHANNELS.UPDATE_DOWNLOAD, () => deps.updateInstaller?.download() ?? noInstaller);
  handle(IPC_CHANNELS.UPDATE_INSTALL, () => deps.updateInstaller?.install() ?? { ok: false, error: 'Updates are not available' });

  handle(IPC_CHANNELS.GET_PRINTER_CALIBRATION, () => {
    return calibrationFor(configStore.loadConfig());
  });

  handle(
    IPC_CHANNELS.SAVE_PRINTER_CALIBRATION,
    (_event, rawPartial?: unknown) => {
      const partial = v.validateCalibrationPatch(rawPartial);
      const cfg = configStore.loadConfig();
      const saved = saveCalibration(userDataDir(), { ...partial, paperWidthMm: cfg.paperWidthMm });
      return { ...saved, paperWidthMm: cfg.paperWidthMm };
    }
  );

  handle(
    IPC_CHANNELS.PRINT_CALIBRATION_SLIP,
    async (_event, rawOpts?: unknown) => {
      const opts = v.validatePrintOptions(rawOpts);
      const cfg = configStore.loadConfig();
      const calibration = calibrationFor({
        ...cfg,
        paperWidthMm: opts?.paperWidthMm === 58 ? 58 : opts?.paperWidthMm === 80 ? 80 : cfg.paperWidthMm,
      });
      const deviceName = (opts?.deviceName || cfg.printerName || '').trim() || undefined;
      const context = { appVersion, printerName: deviceName };

      if (calibration.rawMode) {
        return printRawEscPos(buildCalibrationSlipEscPos(calibration, context), {
          deviceName,
          documentName: 'PharmaCore Calibration Slip',
        });
      }

      return printReceiptHtml(
        buildCalibrationSlipHtml(calibration, context),
        { deviceName, paperWidthMm: calibration.paperWidthMm, margins: calibration.margins, openDrawer: false },
        cfg
      );
    }
  );

  handle(IPC_CHANNELS.SCANNER_DIAGNOSE, (_event, rawSamples?: unknown) => {
    return diagnoseWedge(v.validateScannerSamples(rawSamples));
  });

  handle(IPC_CHANNELS.SCANNER_SET_CAPTURE, (_event, rawEnabled?: unknown) => {
    return v.validateBoolean(rawEnabled ?? false, 'enabled') ? capture.enable() : capture.disable();
  });

  handle(IPC_CHANNELS.GET_BACKUP_STATUS, () => deps.backupScheduler.getStatus());

  handle(IPC_CHANNELS.BACKUP_NOW, () => deps.backupScheduler.runNow('manual'));

  // "Safe upgrade" on the engine error screen: back up, migrate, then start the engine again.
  handle(IPC_CHANNELS.RUN_SAFE_UPGRADE, async () => {
    const cfg = configStore.loadConfig();
    const upgraded = await sidecar.upgradeNow(cfg);
    if (!upgraded.ok) return { ok: false, error: upgraded.error };
    try {
      await sidecar.start(cfg);
      if (windowManager.isShowingSplash && getLoopbackPort() > 0) await windowManager.loadApp(getLoopbackPort());
      return { ok: true };
    } catch (err: unknown) {
      return { ok: false, error: err instanceof Error ? err.message : 'The engine did not start after the upgrade' };
    }
  });

  // Setup wizard (local pages only).
  wizardHandle(IPC_CHANNELS.SETUP_GET_STATE, () =>
    buildSetupState({ configStore, appVersion, isPackaged: deps.isPackaged, stateStore: new SetupStateStore(userDataDir()) }));

  wizardHandle(IPC_CHANNELS.SETUP_PICK_FOLDER, async () => {
    const chosen = await (deps.pickFolderFn ??
      (async () => {
        const win = windowManager.window;
        const options = { properties: ['openDirectory', 'createDirectory'] as Array<'openDirectory' | 'createDirectory'>, title: 'اختر مجلد النسخ الاحتياطي / Choose the backup folder' };
        const res = win ? await dialog.showOpenDialog(win, options) : await dialog.showOpenDialog(options);
        return res.canceled || res.filePaths.length === 0 ? null : res.filePaths[0];
      }))();
    if (!chosen) return { ok: false, cancelled: true };
    return { ok: true, path: chosen };
  });

  wizardHandle(IPC_CHANNELS.SETUP_CHECK_FOLDER, (_event, rawFolder: unknown) => {
    return checkFolder(v.validateFolderPath(rawFolder, 'backup folder', false));
  });

  wizardHandle(IPC_CHANNELS.SETUP_COMPLETE, (_event, rawInput: unknown) => deps.runSetup(v.validateSetupInput(rawInput)));

  // Non-secret wizard fields only; the store whitelists them and never persists a password.
  wizardHandle(IPC_CHANNELS.SETUP_SAVE_DRAFT, (_event, rawDraft: unknown) => {
    new SetupStateStore(userDataDir()).saveDraft(rawDraft);
    return { ok: true };
  });
}
