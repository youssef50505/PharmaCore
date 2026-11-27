import { contextBridge, ipcRenderer, IpcRendererEvent } from 'electron';
import { IPC_CHANNELS } from './shared/channels';
import {
  DesktopBridge,
  DesktopConfig,
  DesktopEngineStatus,
  DesktopPrinterCalibration,
  DesktopScannerDiagnostics,
  DesktopScannerSample,
  DesktopScannerScanEvent,
} from './shared/types';

function resolveAppVersion(): string {
  try {
    // package.json sits one directory above compiled dist/preload.js
    const pkg = require('../package.json') as { version?: string };
    if (pkg && typeof pkg.version === 'string' && pkg.version.trim()) {
      return pkg.version.trim();
    }
  } catch {
    // fallback below
  }
  return process.env.npm_package_version || '2.0.0';
}

const bridge: DesktopBridge = {
  isDesktop: true,
  platform: process.platform,
  appVersion: resolveAppVersion(),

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

  checkConnection: (serverUrl) => ipcRenderer.invoke(IPC_CHANNELS.CHECK_CONNECTION, serverUrl),
  discoverLanServers: (port) => ipcRenderer.invoke(IPC_CHANNELS.DISCOVER_LAN_SERVERS, port),
  restartBackend: () => ipcRenderer.invoke(IPC_CHANNELS.RESTART_BACKEND),
  checkForUpdates: () => ipcRenderer.invoke(IPC_CHANNELS.CHECK_FOR_UPDATES),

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
