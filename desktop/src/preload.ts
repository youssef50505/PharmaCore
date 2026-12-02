import { contextBridge, ipcRenderer, IpcRendererEvent } from 'electron';
import { IPC_CHANNELS } from './shared/channels';
import { VERSION_ARG_PREFIX } from './shared/versionArg';
import {
  DesktopBridge,
  DesktopConfig,
  DesktopEngineStatus,
  DesktopPrinterCalibration,
  DesktopScannerSample,
  DesktopScannerScanEvent,
  DesktopUpdateState,
} from './shared/types';

/**
 * The preload runs in the sandbox, where it cannot read package.json. The main process passes the version in as a
 * process argument (`webPreferences.additionalArguments`).
 */
export function readAppVersion(argv: readonly string[] = process.argv): string {
  const arg = argv.find((a) => a.startsWith(VERSION_ARG_PREFIX));
  const value = arg ? arg.slice(VERSION_ARG_PREFIX.length).trim() : '';
  return /^[0-9A-Za-z.+-]{1,40}$/.test(value) ? value : '';
}

const bridge: DesktopBridge = {
  isDesktop: true,
  platform: process.platform,
  appVersion: readAppVersion(),

  getConfig: () => ipcRenderer.invoke(IPC_CHANNELS.GET_CONFIG),
  saveConfig: (partial: Partial<DesktopConfig>) => ipcRenderer.invoke(IPC_CHANNELS.SAVE_CONFIG, partial),
  getStatus: () => ipcRenderer.invoke(IPC_CHANNELS.GET_STATUS),

  listPrinters: () => ipcRenderer.invoke(IPC_CHANNELS.LIST_PRINTERS),
  printSilent: (options) => ipcRenderer.invoke(IPC_CHANNELS.PRINT_SILENT, options || {}),
  printReceiptHtml: (html, options) => ipcRenderer.invoke(IPC_CHANNELS.PRINT_RECEIPT_HTML, html, options || {}),
  printTestReceipt: (options) => ipcRenderer.invoke(IPC_CHANNELS.PRINT_TEST_RECEIPT, options || {}),
  openCashDrawer: (deviceName) => ipcRenderer.invoke(IPC_CHANNELS.OPEN_CASH_DRAWER, deviceName),

  openPath: (target) => ipcRenderer.invoke(IPC_CHANNELS.OPEN_PATH, target),
  getLogs: (target, lines) => ipcRenderer.invoke(IPC_CHANNELS.GET_LOGS, target, lines),
  listLocalBackups: () => ipcRenderer.invoke(IPC_CHANNELS.LIST_LOCAL_BACKUPS),
  exportBackupToDisk: (filename) => ipcRenderer.invoke(IPC_CHANNELS.EXPORT_BACKUP_TO_DISK, filename),
  saveDiagnosticsToDisk: (json, suggestedName) => ipcRenderer.invoke(IPC_CHANNELS.SAVE_DIAGNOSTICS_TO_DISK, json, suggestedName),
  getBackupStatus: () => ipcRenderer.invoke(IPC_CHANNELS.GET_BACKUP_STATUS),
  backupNow: () => ipcRenderer.invoke(IPC_CHANNELS.BACKUP_NOW),
  runSafeUpgrade: () => ipcRenderer.invoke(IPC_CHANNELS.RUN_SAFE_UPGRADE),
  setup: {
    getState: () => ipcRenderer.invoke(IPC_CHANNELS.SETUP_GET_STATE),
    pickFolder: () => ipcRenderer.invoke(IPC_CHANNELS.SETUP_PICK_FOLDER),
    checkFolder: (folder: string) => ipcRenderer.invoke(IPC_CHANNELS.SETUP_CHECK_FOLDER, folder),
    complete: (input) => ipcRenderer.invoke(IPC_CHANNELS.SETUP_COMPLETE, input),
    saveDraft: (draft) => ipcRenderer.invoke(IPC_CHANNELS.SETUP_SAVE_DRAFT, draft),
  },

  checkConnection: (serverUrl) => ipcRenderer.invoke(IPC_CHANNELS.CHECK_CONNECTION, serverUrl),
  discoverLanServers: (port) => ipcRenderer.invoke(IPC_CHANNELS.DISCOVER_LAN_SERVERS, port),
  restartBackend: () => ipcRenderer.invoke(IPC_CHANNELS.RESTART_BACKEND),
  checkForUpdates: () => ipcRenderer.invoke(IPC_CHANNELS.CHECK_FOR_UPDATES),
  getUpdateState: () => ipcRenderer.invoke(IPC_CHANNELS.UPDATE_GET_STATE),
  checkUpdate: () => ipcRenderer.invoke(IPC_CHANNELS.UPDATE_CHECK),
  downloadUpdate: () => ipcRenderer.invoke(IPC_CHANNELS.UPDATE_DOWNLOAD),
  installUpdate: () => ipcRenderer.invoke(IPC_CHANNELS.UPDATE_INSTALL),
  onUpdateState: (cb: (state: DesktopUpdateState) => void) => {
    const listener = (_event: IpcRendererEvent, state: DesktopUpdateState) => cb(state);
    ipcRenderer.on(IPC_CHANNELS.UPDATE_STATE_CHANGED, listener);
    return () => {
      ipcRenderer.removeListener(IPC_CHANNELS.UPDATE_STATE_CHANGED, listener);
    };
  },

  getPrinterCalibration: () => ipcRenderer.invoke(IPC_CHANNELS.GET_PRINTER_CALIBRATION),
  savePrinterCalibration: (partial: Partial<DesktopPrinterCalibration>) =>
    ipcRenderer.invoke(IPC_CHANNELS.SAVE_PRINTER_CALIBRATION, partial || {}),
  printCalibrationSlip: (options) => ipcRenderer.invoke(IPC_CHANNELS.PRINT_CALIBRATION_SLIP, options || {}),
  setScannerCapture: (enabled: boolean) => ipcRenderer.invoke(IPC_CHANNELS.SCANNER_SET_CAPTURE, enabled),
  diagnoseScanner: (samples: DesktopScannerSample[]) =>
    ipcRenderer.invoke(IPC_CHANNELS.SCANNER_DIAGNOSE, samples || []),

  onStatusChange: (cb: (status: DesktopEngineStatus) => void) => {
    const listener = (_event: IpcRendererEvent, status: DesktopEngineStatus) => cb(status);
    ipcRenderer.on(IPC_CHANNELS.STATUS_CHANGED, listener);
    return () => {
      ipcRenderer.removeListener(IPC_CHANNELS.STATUS_CHANGED, listener);
    };
  },

  onNavigate: (cb: (page: string) => void) => {
    const listener = (_event: IpcRendererEvent, page: string) => cb(page);
    ipcRenderer.on(IPC_CHANNELS.NAVIGATE, listener);
    return () => {
      ipcRenderer.removeListener(IPC_CHANNELS.NAVIGATE, listener);
    };
  },

  onScannerScan: (cb: (payload: DesktopScannerScanEvent) => void) => {
    const listener = (_event: IpcRendererEvent, payload: DesktopScannerScanEvent) => cb(payload);
    ipcRenderer.on(IPC_CHANNELS.SCANNER_SCAN, listener);
    return () => {
      ipcRenderer.removeListener(IPC_CHANNELS.SCANNER_SCAN, listener);
    };
  },
};

contextBridge.exposeInMainWorld('pharmacoreDesktop', bridge);
