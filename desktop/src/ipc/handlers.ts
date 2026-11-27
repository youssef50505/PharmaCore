import { ipcMain, shell } from 'electron';
import { exportBackupToDisk, listLocalBackups } from '../backup/localBackup';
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
import { WindowManager } from '../window/windowManager';

export interface IpcHandlerDeps {
  configStore: ConfigStore;
  sidecar: SidecarManager;
  windowManager: WindowManager;
  updater: DesktopUpdater;
  getLoopbackPort: () => number;
  appVersion: string;
  /** Injected for tests; defaults to the real scanner capture bound to the main window. */
  scannerCapture?: ScannerCapture;
}

export function registerIpcHandlers(deps: IpcHandlerDeps): void {
  const { configStore, sidecar, windowManager, updater, getLoopbackPort, appVersion } = deps;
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

  ipcMain.handle(IPC_CHANNELS.GET_CONFIG, () => configStore.loadConfig());

  ipcMain.handle(IPC_CHANNELS.SAVE_CONFIG, async (_event, partial: Partial<DesktopConfig>) => {
    const prev = configStore.loadConfig();
    const next = configStore.saveConfig(partial || {});

    const localRestartNeeded =
      next.mode === 'local' &&
      (prev.mode !== 'local' ||
        prev.localPort !== next.localPort ||
        prev.databaseUrl !== next.databaseUrl);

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

    return next;
  });

  ipcMain.handle(IPC_CHANNELS.GET_STATUS, () => sidecar.getStatus());

  ipcMain.handle(IPC_CHANNELS.LIST_PRINTERS, async () => {
    return listPrinters(windowManager.window?.webContents);
  });

  ipcMain.handle(
    IPC_CHANNELS.PRINT_SILENT,
    async (_event, opts?: { deviceName?: string; copies?: number }) => {
      const cfg = configStore.loadConfig();
      return printSilent(windowManager.window?.webContents, opts || {}, cfg.printerName);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.PRINT_RECEIPT_HTML,
    async (
      _event,
      html: string,
      opts?: {
        deviceName?: string;
        copies?: number;
        paperWidthMm?: 80 | 58;
        openDrawer?: boolean;
        margins?: Partial<DesktopReceiptMargins>;
      }
    ) => {
      const cfg = configStore.loadConfig();
      const calibration = calibrationFor(cfg);
      return printReceiptHtml(html, { ...(opts || {}), margins: opts?.margins ?? calibration.margins }, cfg);
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.PRINT_TEST_RECEIPT,
    async (_event, opts?: { deviceName?: string; paperWidthMm?: 80 | 58 }) => {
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

  ipcMain.handle(IPC_CHANNELS.OPEN_CASH_DRAWER, async (_event, deviceName?: string) => {
    const cfg = configStore.loadConfig();
    return openCashDrawer(deviceName || cfg.printerName || undefined);
  });

  ipcMain.handle(IPC_CHANNELS.OPEN_PATH, async (_event, target: 'backups' | 'logs' | 'data') => {
    const dirs = configStore.getUserDataDirs();
    const map: Record<'backups' | 'logs' | 'data', string> = {
      backups: dirs.backupDir,
      logs: dirs.logDir,
      data: dirs.dataDir,
    };
    const err = await shell.openPath(map[target] || dirs.backupDir);
    return err ? { ok: false, error: err } : { ok: true };
  });

  ipcMain.handle(
    IPC_CHANNELS.GET_LOGS,
    async (_event, target: 'backend' | 'desktop', lines?: number) => {
      const dirs = configStore.getUserDataDirs();
      const safeTarget = target === 'desktop' ? 'desktop' : 'backend';
      return readLogTail(dirs.logDir, safeTarget, lines);
    }
  );

  ipcMain.handle(IPC_CHANNELS.LIST_LOCAL_BACKUPS, async () => {
    const dirs = configStore.getUserDataDirs();
    return listLocalBackups(dirs.backupDir);
  });

  ipcMain.handle(IPC_CHANNELS.EXPORT_BACKUP_TO_DISK, async (_event, filename?: string) => {
    const dirs = configStore.getUserDataDirs();
    return exportBackupToDisk({
      backupDir: dirs.backupDir,
      filename,
      parentWindow: windowManager.window,
    });
  });

  ipcMain.handle(IPC_CHANNELS.CHECK_CONNECTION, async (_event, serverUrl: string) => {
    const res = await httpHealthCheck(serverUrl, 5000);
    return { ok: res.ok, latencyMs: res.latencyMs, detail: res.detail };
  });

  ipcMain.handle(IPC_CHANNELS.DISCOVER_LAN_SERVERS, async (_event, port?: number) => {
    return discoverLanServers(port ?? 8000);
  });

  ipcMain.handle(IPC_CHANNELS.RESTART_BACKEND, async () => {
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

  ipcMain.handle(IPC_CHANNELS.CHECK_FOR_UPDATES, async () => {
    const cfg = configStore.loadConfig();
    return updater.checkForUpdates(appVersion, cfg.updateFeedUrl);
  });

  ipcMain.handle(IPC_CHANNELS.GET_PRINTER_CALIBRATION, () => {
    return calibrationFor(configStore.loadConfig());
  });

  ipcMain.handle(
    IPC_CHANNELS.SAVE_PRINTER_CALIBRATION,
    (_event, partial?: Partial<DesktopPrinterCalibration>) => {
      const cfg = configStore.loadConfig();
      const saved = saveCalibration(userDataDir(), { ...(partial || {}), paperWidthMm: cfg.paperWidthMm });
      return { ...saved, paperWidthMm: cfg.paperWidthMm };
    }
  );

  ipcMain.handle(
    IPC_CHANNELS.PRINT_CALIBRATION_SLIP,
    async (_event, opts?: { deviceName?: string; paperWidthMm?: 80 | 58 }) => {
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

  ipcMain.handle(IPC_CHANNELS.SCANNER_DIAGNOSE, (_event, samples?: DesktopScannerSample[]) => {
    return diagnoseWedge(Array.isArray(samples) ? samples : []);
  });

  ipcMain.handle(IPC_CHANNELS.SCANNER_SET_CAPTURE, (_event, enabled?: boolean) => {
    return enabled ? capture.enable() : capture.disable();
  });
}
