import type { IpcErrorCode, IpcErrorParams } from './ipcCodes';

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
  /** Folder for backups. Empty means the default `backups` folder inside the app data directory. */
  backupDir: string;
  autoBackupEnabled: boolean;
  /** Hours between automatic local backups (1-168). */
  autoBackupIntervalHours: number;
  /** How many routine backups to keep (3-365). Older ones are deleted after a new one verifies. */
  autoBackupKeep: number;
  /** One more backup when the app closes (after the engine has stopped), if the last one is older than 30 minutes. */
  backupOnExit: boolean;
}

export interface DesktopPrinterInfo {
  name: string;
  displayName: string;
  isDefault: boolean;
}

export type EngineFailureKind =
  | 'schema_out_of_date'
  | 'database_newer'
  | 'upgrade_blocked'
  | 'backup_failed'
  | 'port_in_use'
  | 'database_unreachable'
  | 'config_refused'
  | 'engine_missing'
  | 'install_incomplete'
  | 'crashed'
  | 'unknown';

export interface BilingualText {
  ar: string;
  en: string;
}

/** What went wrong with the engine, in words a pharmacy owner can act on. Built by `sidecar/failure.ts`. */
export interface DesktopEngineFailure {
  kind: EngineFailureKind;
  title: BilingualText;
  summary: BilingualText;
  steps: { ar: string[]; en: string[] };
  /** Last lines of the engine's own output, for support. May be long. */
  technical: string;
  /** True when running the safe upgrade (backup first, then migrate) can fix it. */
  canRunUpgrade: boolean;
  /** The data was not changed by the failed start. Shown as reassurance. */
  dataUntouched: boolean;
  backupDir: string;
  logFile: string;
}

export interface DesktopEngineStatus {
  state: 'starting' | 'running' | 'restarting' | 'lan' | 'stopped' | 'error';
  mode: 'local' | 'lan';
  apiUrl: string;
  pid?: number;
  restarts: number;
  lastError?: string;
  /** Set together with `state: 'error'` when the cause is understood. */
  failure?: DesktopEngineFailure;
  /** Which part of a start is in progress: pre-start database upgrade, or the engine itself. */
  phase?: 'upgrade' | 'engine';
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

/** In-app update: check, download with progress, restart to install. */
export type UpdateErrorCode = 'dev-mode' | 'offline' | 'feed' | 'unknown';

export interface DesktopUpdateState {
  state: 'idle' | 'checking' | 'none' | 'available' | 'downloading' | 'downloaded' | 'error';
  currentVersion: string;
  version?: string;
  /** Plain-text release notes (the release text itself is what the maintainers wrote, Arabic and English). */
  notes?: string;
  /** 0-100 while downloading. */
  percent?: number;
  error?: string;
  /** Machine-readable cause so the UI can show a friendly localized message. */
  errorCode?: UpdateErrorCode;
}

export interface DesktopBackupEntry {
  name: string;
  sizeBytes: number;
  modifiedAt: string;
}

export interface DesktopBackupStatus {
  /** `off` when automatic backups are disabled, `engine` when the engine's own encrypted backups are used,
   *  `not_applicable` for a LAN terminal or a PostgreSQL database (the server backs up itself). */
  mode: 'on' | 'off' | 'engine' | 'not_applicable';
  note?: string;
  backupDir: string;
  /** The folder the user chose was not usable, so the default folder is in use. */
  folderFallback: boolean;
  intervalHours: number;
  keep: number;
  lastAttemptAt?: string;
  lastSuccessAt?: string;
  lastFile?: string;
  lastSizeBytes?: number;
  lastVerifiedAt?: string;
  lastVerifiedFile?: string;
  lastError?: string;
  consecutiveFailures: number;
  nextDueAt?: string;
  running: boolean;
}

export interface DesktopBackupRunResult {
  ok: boolean;
  file?: string;
  sizeBytes?: number;
  verified?: boolean;
  pruned?: string[];
  error?: string;
  skipped?: string;
}

export interface DesktopReceiptMargins {
  leftMm: number;
  rightMm: number;
  topMm: number;
  bottomMm: number;
}

export interface DesktopPrinterCalibration {
  paperWidthMm: 80 | 58;
  margins: DesktopReceiptMargins;
  horizontalOffsetDots: number;
  arabicCodePage: number;
  rawMode: boolean;
  updatedAt?: string;
}

export interface DesktopScannerSample {
  key: string;
  at: number;
}

export interface DesktopScannerFields {
  isGs1: boolean;
  gtin: string;
  ean13: string;
  expiryDate: string | null;
  batchNumber: string;
  serialNumber: string;
  isExpired: boolean;
  checkDigitValid: boolean | null;
  warnings: string[];
}

export interface DesktopScannerDiagnostics {
  keystrokes: number;
  durationMs: number;
  averageGapMs: number;
  maxGapMs: number;
  charsPerSecond: number;
  looksLikeScanner: boolean;
  verdict: string;
  raw: string;
  scan: DesktopScannerFields;
}

export interface DesktopScannerScanEvent {
  raw: string;
  durationMs: number;
  keystrokes: number;
  samples: DesktopScannerSample[];
  scan: DesktopScannerFields;
}

/** What a save-config call answers: the stored config, or the code and parameters of a refusal the panel words
 *  itself (frontend/src/modules/platform/lib/desktopErrors.ts). `message` is the English line for the log. */
export interface SaveConfigResult {
  ok: boolean;
  config?: DesktopConfig;
  /** True when the save restarted the bundled engine (port, database address, mode or backup folder). */
  restarted?: boolean;
  code?: IpcErrorCode;
  params?: IpcErrorParams;
  message?: string;
}

export interface DesktopBridge {
  isDesktop: true;
  platform: string;
  appVersion: string;
  getConfig: () => Promise<DesktopConfig>;
  saveConfig: (partial: Partial<DesktopConfig>) => Promise<SaveConfigResult>;
  getStatus: () => Promise<DesktopEngineStatus>;
  listPrinters: () => Promise<DesktopPrinterInfo[]>;
  printSilent: (options?: { deviceName?: string; copies?: number }) => Promise<{ ok: boolean; error?: string }>;
  printReceiptHtml: (
    html: string,
    options?: { deviceName?: string; copies?: number; paperWidthMm?: 80 | 58; openDrawer?: boolean }
  ) => Promise<{ ok: boolean; error?: string; drawer?: { ok: boolean; error?: string } }>;
  printTestReceipt: (options?: { deviceName?: string; paperWidthMm?: 80 | 58 }) => Promise<{ ok: boolean; error?: string }>;
  openCashDrawer: (deviceName?: string) => Promise<{ ok: boolean; error?: string }>;
  openPath: (target: 'backups' | 'logs' | 'data') => Promise<{ ok: boolean; error?: string }>;
  getLogs: (target: 'backend' | 'desktop', lines?: number) => Promise<{ ok: boolean; content: string; path: string }>;
  listLocalBackups: () => Promise<DesktopBackupEntry[]>;
  exportBackupToDisk: (filename?: string) => Promise<{ ok: boolean; savedTo?: string; error?: string }>;
  saveDiagnosticsToDisk: (
    json: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; savedTo?: string; canceled?: boolean; error?: string }>;
  getBackupStatus: () => Promise<DesktopBackupStatus>;
  backupNow: () => Promise<DesktopBackupRunResult>;
  runSafeUpgrade: () => Promise<{ ok: boolean; error?: string }>;
  setup: DesktopSetupBridge;
  checkConnection: (serverUrl: string) => Promise<{ ok: boolean; latencyMs?: number; detail?: string }>;
  discoverLanServers: (port?: number) => Promise<DesktopLanServer[]>;
  restartBackend: () => Promise<{ ok: boolean; error?: string }>;
  checkForUpdates: () => Promise<DesktopUpdateInfo>;
  getUpdateState: () => Promise<DesktopUpdateState>;
  checkUpdate: () => Promise<DesktopUpdateState>;
  downloadUpdate: () => Promise<DesktopUpdateState>;
  installUpdate: () => Promise<{ ok: boolean; error?: string }>;
  onUpdateState: (cb: (state: DesktopUpdateState) => void) => () => void;
  onStatusChange: (cb: (status: DesktopEngineStatus) => void) => () => void;
  onNavigate: (cb: (page: string) => void) => () => void;
  getPrinterCalibration: () => Promise<DesktopPrinterCalibration>;
  savePrinterCalibration: (partial: Partial<DesktopPrinterCalibration>) => Promise<DesktopPrinterCalibration>;
  printCalibrationSlip: (options?: {
    deviceName?: string;
    paperWidthMm?: 80 | 58;
  }) => Promise<{ ok: boolean; error?: string }>;
  setScannerCapture: (enabled: boolean) => Promise<{ ok: boolean; error?: string }>;
  diagnoseScanner: (samples: DesktopScannerSample[]) => Promise<DesktopScannerDiagnostics>;
  onScannerScan: (cb: (payload: DesktopScannerScanEvent) => void) => () => void;
}

export interface SetupAdminInput {
  pharmacyNameAr: string;
  pharmacyNameEn: string;
  branchNameAr: string;
  branchNameEn: string;
  ownerUsername: string;
  ownerFullNameAr: string;
  ownerFullNameEn: string;
  ownerPassword: string;
}

export interface SetupDraft {
  pharmacyNameAr?: string;
  pharmacyNameEn?: string;
  branchNameAr?: string;
  branchNameEn?: string;
  ownerUsername?: string;
  ownerFullNameAr?: string;
  ownerFullNameEn?: string;
}

export interface SetupCompleteInput {
  mode: 'local' | 'lan';
  lanServerUrl: string;
  backup: {
    dir: string;
    enabled: boolean;
    intervalHours: number;
    keep: number;
    onExit: boolean;
  };
  printer: { name: string; paperWidthMm: 80 | 58; autoOpenCashDrawer: boolean };
  /** Required for a local install whose database has no accounts yet. */
  admin?: SetupAdminInput;
}

export interface SetupState {
  mode: 'local' | 'lan';
  lanServerUrl: string;
  defaultBackupDir: string;
  backupDir: string;
  autoBackupEnabled: boolean;
  autoBackupIntervalHours: number;
  autoBackupKeep: number;
  backupOnExit: boolean;
  printerName: string;
  paperWidthMm: 80 | 58;
  autoOpenCashDrawer: boolean;
  isPackaged: boolean;
  version: string;
  /** A database with data already exists in this PC's app data folder (reinstall): no new owner account is needed. */
  hasExistingData: boolean;
  /** Non-secret account fields saved from an earlier, unfinished wizard session. Passwords are never saved. */
  draft?: SetupDraft;
}

export type SetupStep = 'config' | 'engine' | 'account' | 'backup' | 'finish';

export interface SetupCompleteResult {
  ok: boolean;
  step?: SetupStep;
  error?: string;
  /** Machine-readable cause so the wizard can mark the right field. */
  code?: string;
  failure?: DesktopEngineFailure;
}

export interface DesktopSetupBridge {
  getState: () => Promise<SetupState>;
  pickFolder: () => Promise<{ ok: boolean; path?: string; cancelled?: boolean; error?: string }>;
  checkFolder: (folder: string) => Promise<{ ok: boolean; error?: string; freeBytes?: number }>;
  complete: (input: SetupCompleteInput) => Promise<SetupCompleteResult>;
  saveDraft: (draft: SetupDraft) => Promise<{ ok: boolean }>;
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
