export interface DesktopConfig {
  mode: 'local' | 'lan';
  lanServerUrl: string;
  localPort: number;
  databaseUrl: string;
  printerName: string;
  silentPrint: boolean;
  paperWidthMm: 80 | 58;
  autoOpenCashDrawer: boolean;
  updateFeedUrl: string;
}

export interface DesktopPrinterInfo {
  name: string;
  displayName: string;
  isDefault: boolean;
  status?: number;
}

export interface DesktopEngineStatus {
  state: 'starting' | 'running' | 'restarting' | 'lan' | 'stopped' | 'error';
  mode: 'local' | 'lan';
  apiUrl: string;
  pid?: number;
  restarts: number;
  lastError?: string;
  version: string;
  isPackaged: boolean;
}

export interface DesktopLanServer {
  url: string;
  latencyMs: number;
  system?: string;
}

export interface DesktopUpdateInfo {
  checked: boolean;
  currentVersion: string;
  latestVersion?: string;
  updateAvailable: boolean;
  releaseUrl?: string;
  notes?: string;
  error?: string;
}

export interface DesktopBackupEntry {
  name: string;
  sizeBytes: number;
  modifiedAt: string;
}

export interface DesktopBridge {
  isDesktop: true;
  platform: string;
  appVersion: string;
  getConfig: () => Promise<DesktopConfig>;
  saveConfig: (partial: Partial<DesktopConfig>) => Promise<DesktopConfig>;
  getStatus: () => Promise<DesktopEngineStatus>;
  listPrinters: () => Promise<DesktopPrinterInfo[]>;
  printSilent: (options?: { deviceName?: string; copies?: number }) => Promise<{ ok: boolean; error?: string }>;
  printReceiptHtml: (
    html: string,
    options?: { deviceName?: string; copies?: number; paperWidthMm?: 80 | 58; openDrawer?: boolean }
  ) => Promise<{ ok: boolean; error?: string }>;
  printTestReceipt: (options?: { deviceName?: string; paperWidthMm?: 80 | 58 }) => Promise<{ ok: boolean; error?: string }>;
  openCashDrawer: (deviceName?: string) => Promise<{ ok: boolean; error?: string }>;
  openPath: (target: 'backups' | 'logs' | 'data') => Promise<{ ok: boolean; error?: string }>;
  getLogs: (target: 'backend' | 'desktop', lines?: number) => Promise<{ ok: boolean; content: string; path: string }>;
  listLocalBackups: () => Promise<DesktopBackupEntry[]>;
  exportBackupToDisk: (filename?: string) => Promise<{ ok: boolean; savedTo?: string; error?: string }>;
  checkConnection: (serverUrl: string) => Promise<{ ok: boolean; latencyMs?: number; detail?: string }>;
  discoverLanServers: (port?: number) => Promise<DesktopLanServer[]>;
  restartBackend: () => Promise<{ ok: boolean; error?: string }>;
  checkForUpdates: () => Promise<DesktopUpdateInfo>;
  onStatusChange: (cb: (status: DesktopEngineStatus) => void) => () => void;
  onNavigate: (cb: (page: string) => void) => () => void;
}

export interface WindowBounds {
  x?: number;
  y?: number;
  width: number;
  height: number;
  isMaximized: boolean;
}

export interface UserDataDirs {
  userData: string;
  dataDir: string;
  backupDir: string;
  logDir: string;
}

export interface HealthCheckResult {
  ok: boolean;
  latencyMs: number;
  detail?: string;
  system?: string;
}
