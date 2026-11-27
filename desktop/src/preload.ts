import { contextBridge, ipcRenderer } from 'electron';

export interface DesktopConfig {
  mode: 'local' | 'lan';
  lanServerUrl: string;
  localPort: number;
  databaseUrl: string;
  printerName: string;
  silentPrint: boolean;
  paperWidthMm: 80 | 58;
}

export interface DesktopPrinterInfo {
  name: string;
  displayName: string;
  isDefault: boolean;
}

export interface DesktopBridge {
  isDesktop: true;
  platform: string;
  getConfig: () => Promise<DesktopConfig>;
  saveConfig: (partial: Partial<DesktopConfig>) => Promise<DesktopConfig>;
  listPrinters: () => Promise<DesktopPrinterInfo[]>;
  printSilent: (options?: { deviceName?: string; copies?: number }) => Promise<{ ok: boolean; error?: string }>;
  openPath: (target: 'backups' | 'logs' | 'data') => Promise<{ ok: boolean; error?: string }>;
  checkConnection: (serverUrl: string) => Promise<{ ok: boolean; latencyMs?: number; detail?: string }>;
  restartBackend: () => Promise<{ ok: boolean; error?: string }>;
}

const bridge: DesktopBridge = {
  isDesktop: true,
  platform: process.platform,
  getConfig: () => ipcRenderer.invoke('pharmacore:get-config'),
  saveConfig: (partial) => ipcRenderer.invoke('pharmacore:save-config', partial),
  listPrinters: () => ipcRenderer.invoke('pharmacore:list-printers'),
  printSilent: (options) => ipcRenderer.invoke('pharmacore:print-silent', options || {}),
  openPath: (target) => ipcRenderer.invoke('pharmacore:open-path', target),
  checkConnection: (serverUrl) => ipcRenderer.invoke('pharmacore:check-connection', serverUrl),
  restartBackend: () => ipcRenderer.invoke('pharmacore:restart-backend'),
};

contextBridge.exposeInMainWorld('pharmacoreDesktop', bridge);
