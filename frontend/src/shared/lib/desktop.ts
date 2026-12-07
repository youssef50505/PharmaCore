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

/** What a save-config call answers: the stored config, or the code and parameters of a refusal this app words
 *  itself (modules/platform/lib/desktopErrors.ts). `message` is the English line the main process logged. */
export interface SaveConfigResult {
  ok: boolean;
  config?: DesktopConfig;
  /** True when the save restarted the bundled engine, so the till pauses for a few seconds. */
  restarted?: boolean;
  code?: string;
  params?: Record<string, string | number>;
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
  ) => Promise<{ ok: boolean; error?: string }>;
  printTestReceipt: (options?: { deviceName?: string; paperWidthMm?: 80 | 58 }) => Promise<{ ok: boolean; error?: string }>;
  openCashDrawer: (deviceName?: string) => Promise<{ ok: boolean; error?: string }>;
  openPath: (target: 'backups' | 'logs' | 'data') => Promise<{ ok: boolean; error?: string }>;
  getLogs: (target: 'backend' | 'desktop', lines?: number) => Promise<{ ok: boolean; content: string; path: string }>;
  listLocalBackups: () => Promise<DesktopBackupEntry[]>;
  exportBackupToDisk: (filename?: string) => Promise<{ ok: boolean; savedTo?: string; error?: string }>;
  saveDiagnosticsToDisk?: (
    json: string,
    suggestedName?: string
  ) => Promise<{ ok: boolean; savedTo?: string; canceled?: boolean; error?: string }>;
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

declare global {
  interface Window {
    pharmacoreDesktop?: DesktopBridge;
  }
}

export function getDesktopBridge(): DesktopBridge | null {
  if (typeof window !== 'undefined' && window.pharmacoreDesktop?.isDesktop) {
    return window.pharmacoreDesktop;
  }
  return null;
}

export function isDesktopApp(): boolean {
  return getDesktopBridge() !== null;
}

/**
 * Wraps an invoice's `.print-area` inner HTML in a self-contained, crisp
 * thermal receipt document sized for 80mm (76mm printable) or 58mm (54mm printable) rolls.
 */
export function buildThermalReceiptDocument(
  innerHtml: string,
  lang: 'ar' | 'en',
  paperWidthMm: 80 | 58
): string {
  const dir = lang === 'ar' ? 'rtl' : 'ltr';
  const printableWidthMm = paperWidthMm === 58 ? 54 : 76;
  const baseFontPx = paperWidthMm === 58 ? 10 : 12;
  const headingFontPx = paperWidthMm === 58 ? 12 : 14;
  const subFontPx = paperWidthMm === 58 ? 9 : 11;

  return `<!DOCTYPE html>
<html lang="${lang}" dir="${dir}">
<head>
<meta charset="utf-8" />
<style>
  @page { size: ${paperWidthMm}mm auto; margin: 0; }
  html, body {
    margin: 0;
    padding: 0;
    width: ${paperWidthMm}mm;
    background: #ffffff;
    color: #000000;
    /* Arabic is never set in a monospace family: a monospace gives every Arabic letter the same advance, so a
       word prints broken («ص يدل ية» instead of «صيدلية», #1826). Mono is for the Latin and numeric lines only,
       and those ask for it themselves with .font-mono. */
    font-family: 'Cairo', 'Noto Naskh Arabic', 'Noto Sans Arabic', 'Segoe UI', Tahoma, 'DejaVu Sans', Arial, sans-serif;
    font-size: ${baseFontPx}px;
    line-height: 1.35;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  *, *::before, *::after {
    box-sizing: border-box;
    color: #000000 !important;
    background: transparent !important;
    border-color: #000000 !important;
    box-shadow: none !important;
  }
  .thermal-receipt {
    width: ${printableWidthMm}mm;
    /* the roll's printable width, centred on the paper: a thermal head has a 2-4mm unprintable edge on both sides,
       and a slip laid flush against it printed its UUID line off the edge (#1826) */
    margin: 0 auto;
    padding: 2mm 3mm;
    background: #ffffff !important;
  }
  img {
    max-width: ${paperWidthMm === 58 ? 36 : 48}mm;
    max-height: 18mm;
    object-fit: contain;
    display: block;
    margin: 0 auto 4px;
  }
  .flex { display: flex; }
  /* the e-invoice block stacks its UUID above the QR; without flex-direction it printed as one row and ran off the
     roll (#1826) */
  .flex-col { flex-direction: column; }
  .justify-between { justify-content: space-between; }
  .justify-center { justify-content: center; }
  .items-center { align-items: center; }
  .gap-1 { gap: 2px; }
  .gap-2 { gap: 4px; }
  .mx-auto { margin-left: auto; margin-right: auto; }
  /* a 64-character UUID has no space to break at: without this it overflows the printable width and the thermal head
     cuts its first and last characters (#1826) */
  .break-all { word-break: break-all; overflow-wrap: anywhere; }
  .break-normal { word-break: normal; overflow-wrap: normal; }
  .whitespace-nowrap { white-space: nowrap; }
  .leading-tight { line-height: 1.15; }
  .leading-snug { line-height: 1.25; }
  /* the QR is drawn at 24mm: the generic img cap above would otherwise squeeze it to 18mm and letterbox it (#1826) */
  .w-24 { width: 24mm; max-width: 24mm; }
  .h-24 { height: 24mm; max-height: 24mm; }
  .text-center { text-align: center; }
  .text-left { text-align: left; }
  .font-mono { font-family: 'Courier New', Courier, monospace; }
  .font-semibold { font-weight: 600; }
  .font-bold { font-weight: 700; }
  .font-extrabold { font-weight: 800; }
  .text-base { font-size: ${headingFontPx}px; }
  .text-sm { font-size: ${baseFontPx + 1}px; }
  .text-xs { font-size: ${baseFontPx}px; }
  .text-\\[11px\\], .text-\\[10px\\] { font-size: ${subFontPx}px; }
  /* the sizes the slip actually asks for: the shop name, the seller block and the UUID line (#1826) */
  .text-\\[15px\\] { font-size: ${baseFontPx + 2}px; }
  .text-\\[9px\\] { font-size: ${paperWidthMm === 58 ? 7 : 8}px; }
  .text-\\[8\\.5px\\] { font-size: ${paperWidthMm === 58 ? 7 : 8}px; }
  .border { border: none !important; }
  .border-b { border-bottom: 1px dashed #000000; }
  .border-t { border-top: 1px dashed #000000; }
  .p-4 { padding: 0; }
  .pb-2 { padding-bottom: 4px; }
  .pb-3 { padding-bottom: 6px; }
  .pt-1 { padding-top: 2px; }
  /* the voucher's gap above the signature line: without it the two signatures print against the totals (#1827) */
  .pt-6 { padding-top: 12px; }
  /* the shop's logo prints at the size the voucher asks for, not the generic img cap: a logo squeezed to 18mm beside
     an 80mm slip reads as a mistake on a document a customer keeps (#1827) */
  .max-h-16 { max-height: 64px; }
  .max-w-\\[160px\\] { max-width: 160px; }
  .pt-2, .pt-2\\.5 { padding-top: 4px; }
  .mt-0\\.5 { margin-top: 2px; }
  .mt-1 { margin-top: 3px; }
  .mb-1\\.5 { margin-bottom: 4px; }
  .space-y-0\\.5 > * + * { margin-top: 2px; }
  .space-y-1 > * + * { margin-top: 3px; }
  .space-y-1\\.5 > * + * { margin-top: 4px; }
  .space-y-3 > * + * { margin-top: 6px; }
  .hidden { display: none !important; }
</style>
</head>
<body>
  <div class="thermal-receipt">${innerHtml}</div>
</body>
</html>`;
}
