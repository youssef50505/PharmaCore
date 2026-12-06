import { parseServerUrl } from '../server/serverUrl';
import type { IpcErrorCode, IpcErrorParams } from '../shared/ipcCodes';
import type {
  DesktopConfig,
  DesktopPrinterCalibration,
  DesktopScannerSample,
  SetupAdminInput,
  SetupCompleteInput,
} from '../shared/types';

/**
 * Argument checks for every IPC channel. The renderer is a web page: anything it sends is untrusted input, so
 * the main process checks type, size and range before it touches the disk, the printer or the network.
 * A failed check throws {@link InvalidIpcArgument}; the renderer's promise rejects and nothing happens.
 */

export class InvalidIpcArgument extends Error {
  constructor(message: string, readonly code?: IpcErrorCode, readonly params?: IpcErrorParams) {
    super(message);
    this.name = 'InvalidIpcArgument';
  }
}

const MAX_HTML_BYTES = 2_000_000;
const MAX_TEXT = 500;
const MAX_SAMPLES = 500;

function fail(message: string): never {
  throw new InvalidIpcArgument(message);
}

/**
 * A refusal the operator can act on: the panel words the sentence from the code, so the message here is only the
 * log line. Used wherever a wrong value on the control panel is something a person can fix.
 */
function failWith(code: IpcErrorCode, params: IpcErrorParams, message: string): never {
  throw new InvalidIpcArgument(message, code, params);
}

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) && Object.getPrototypeOf(value) === Object.prototype;
}

function optionalObject(value: unknown, what: string): Record<string, unknown> {
  if (value === undefined || value === null) return {};
  if (!isPlainObject(value)) fail(`${what} must be an object`);
  return value;
}

function text(value: unknown, what: string, max = MAX_TEXT): string {
  if (typeof value !== 'string') fail(`${what} must be text`);
  if (value.length > max) fail(`${what} is too long`);
  if (value.includes('\0')) fail(`${what} has an invalid character`);
  return value;
}

function bool(value: unknown, what: string): boolean {
  if (typeof value !== 'boolean') fail(`${what} must be true or false`);
  return value;
}

function int(value: unknown, what: string, min: number, max: number, code?: IpcErrorCode): number {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < min || value > max) {
    const message = `${what} must be a whole number from ${min} to ${max}`;
    if (code) failWith(code, { what, min, max }, message);
    fail(message);
  }
  return value;
}

function oneOf<T extends string | number>(value: unknown, allowed: readonly T[], what: string): T {
  if (!allowed.includes(value as T)) fail(`${what} must be one of ${allowed.join(', ')}`);
  return value as T;
}

const DATABASE_URL = /^(sqlite:\/\/\/|postgres(?:ql)?(?:\+[a-z0-9]+)?:\/\/)/i;

/** A settings patch: only known keys, each checked. Unknown keys are dropped, never stored. */
export function validateConfigPatch(input: unknown): Partial<DesktopConfig> {
  const raw = optionalObject(input, 'settings');
  const out: Partial<DesktopConfig> = {};
  if ('mode' in raw) out.mode = oneOf(raw.mode, ['local', 'lan'] as const, 'mode');
  if ('lanServerUrl' in raw) {
    const url = text(raw.lanServerUrl, 'server address', 300).trim();
    if (url !== '') {
      const parsed = parseServerUrl(url);
      if (!parsed.ok) failWith('server_address_invalid', { reason: parsed.reason ?? 'not valid' }, `server address: ${parsed.reason ?? 'not valid'}`);
    }
    out.lanServerUrl = url;
  }
  if ('localPort' in raw) out.localPort = int(raw.localPort, 'port', 1025, 65535, 'port_range');
  if ('databaseUrl' in raw) {
    const url = text(raw.databaseUrl, 'database address', 500).trim();
    if (url !== '' && !DATABASE_URL.test(url)) failWith('database_address_invalid', {}, 'database address must be a sqlite or postgresql address');
    out.databaseUrl = url;
  }
  if ('printerName' in raw) out.printerName = text(raw.printerName, 'printer name', 200).trim();
  if ('silentPrint' in raw) out.silentPrint = bool(raw.silentPrint, 'silentPrint');
  if ('paperWidthMm' in raw) out.paperWidthMm = oneOf(raw.paperWidthMm, [58, 80] as const, 'paper width');
  if ('autoOpenCashDrawer' in raw) out.autoOpenCashDrawer = bool(raw.autoOpenCashDrawer, 'autoOpenCashDrawer');
  if ('updateFeedUrl' in raw) {
    const url = text(raw.updateFeedUrl, 'update address', 500).trim();
    if (url !== '' && !/^https:\/\//i.test(url)) failWith('update_address_not_https', {}, 'update address must start with https://');
    out.updateFeedUrl = url;
  }
  if ('backupDir' in raw) out.backupDir = validateFolderPath(raw.backupDir, 'backup folder', true);
  if ('autoBackupEnabled' in raw) out.autoBackupEnabled = bool(raw.autoBackupEnabled, 'autoBackupEnabled');
  if ('autoBackupIntervalHours' in raw) out.autoBackupIntervalHours = int(raw.autoBackupIntervalHours, 'backup interval', 1, 168);
  if ('autoBackupKeep' in raw) out.autoBackupKeep = int(raw.autoBackupKeep, 'backups to keep', 3, 365);
  if ('backupOnExit' in raw) out.backupOnExit = bool(raw.backupOnExit, 'backupOnExit');
  return out;
}

/** An absolute folder path typed or picked by the user. Empty means "use the default" when allowed. */
export function validateFolderPath(value: unknown, what: string, allowEmpty: boolean): string {
  const raw = text(value, what, 400).trim();
  if (raw === '') {
    if (allowEmpty) return '';
    fail(`${what} is required`);
  }
  const absolute = /^[a-zA-Z]:[\\/]/.test(raw) || raw.startsWith('\\\\') || raw.startsWith('/');
  if (!absolute) failWith('path_not_absolute', { what }, `${what} must be a full path`);
  if (/(^|[\\/])\.\.([\\/]|$)/.test(raw)) failWith('path_has_parent', { what }, `${what} must not contain ..`);
  return raw;
}

export function validateOpenTarget(value: unknown): 'backups' | 'logs' | 'data' {
  return oneOf(value, ['backups', 'logs', 'data'] as const, 'folder');
}

export function validateLogsArgs(target: unknown, lines: unknown): { target: 'backend' | 'desktop'; lines: number } {
  const which = oneOf(target, ['backend', 'desktop'] as const, 'log');
  if (lines === undefined || lines === null) return { target: which, lines: 200 };
  return { target: which, lines: int(lines, 'lines', 1, 2000) };
}

export function validateBackupFilename(value: unknown): string | undefined {
  if (value === undefined || value === null || value === '') return undefined;
  const name = text(value, 'file name', 200);
  if (/[\\/]/.test(name) || name === '.' || name === '..') fail('file name must not contain a folder');
  return name;
}

export function validateServerUrlArg(value: unknown): string {
  const url = text(value, 'server address', 300);
  const parsed = parseServerUrl(url);
  if (!parsed.ok) failWith('server_address_invalid', { reason: parsed.reason ?? 'not valid' }, `server address: ${parsed.reason ?? 'not valid'}`);
  return url;
}

export function validatePortArg(value: unknown): number {
  if (value === undefined || value === null) return 8000;
  return int(value, 'port', 1, 65535);
}

export interface ValidPrintOptions {
  deviceName?: string;
  copies?: number;
  paperWidthMm?: 80 | 58;
  openDrawer?: boolean;
  margins?: { leftMm?: number; rightMm?: number; topMm?: number; bottomMm?: number };
}

export function validatePrintOptions(value: unknown): ValidPrintOptions {
  const raw = optionalObject(value, 'print options');
  const out: ValidPrintOptions = {};
  if (raw.deviceName !== undefined) out.deviceName = text(raw.deviceName, 'printer name', 200);
  if (raw.copies !== undefined) out.copies = int(raw.copies, 'copies', 1, 10);
  if (raw.paperWidthMm !== undefined) out.paperWidthMm = oneOf(raw.paperWidthMm, [58, 80] as const, 'paper width');
  if (raw.openDrawer !== undefined) out.openDrawer = bool(raw.openDrawer, 'openDrawer');
  if (raw.margins !== undefined) {
    const m = optionalObject(raw.margins, 'margins');
    const margins: NonNullable<ValidPrintOptions['margins']> = {};
    for (const key of ['leftMm', 'rightMm', 'topMm', 'bottomMm'] as const) {
      if (m[key] === undefined) continue;
      const n = m[key];
      if (typeof n !== 'number' || !Number.isFinite(n) || n < 0 || n > 30) fail(`${key} must be from 0 to 30`);
      margins[key] = n;
    }
    out.margins = margins;
  }
  return out;
}

export function validateReceiptHtml(value: unknown): string {
  if (typeof value !== 'string') fail('receipt must be text');
  if (Buffer.byteLength(value, 'utf-8') > MAX_HTML_BYTES) fail('receipt is too large');
  return value;
}

export function validateCalibrationPatch(value: unknown): Partial<DesktopPrinterCalibration> {
  const raw = optionalObject(value, 'calibration');
  const out: Partial<DesktopPrinterCalibration> = {};
  if (raw.paperWidthMm !== undefined) out.paperWidthMm = oneOf(raw.paperWidthMm, [58, 80] as const, 'paper width');
  if (raw.horizontalOffsetDots !== undefined) out.horizontalOffsetDots = int(raw.horizontalOffsetDots, 'offset', 0, 64);
  if (raw.arabicCodePage !== undefined) out.arabicCodePage = int(raw.arabicCodePage, 'code page', 0, 255);
  if (raw.rawMode !== undefined) out.rawMode = bool(raw.rawMode, 'rawMode');
  if (raw.margins !== undefined) {
    const m = optionalObject(raw.margins, 'margins');
    const margins: Record<string, number> = {};
    for (const key of ['leftMm', 'rightMm', 'topMm', 'bottomMm']) {
      if (m[key] === undefined) continue;
      const n = m[key];
      if (typeof n !== 'number' || !Number.isFinite(n) || n < 0 || n > 30) fail(`${key} must be from 0 to 30`);
      margins[key] = n;
    }
    out.margins = margins as unknown as DesktopPrinterCalibration['margins'];
  }
  return out;
}

export function validateScannerSamples(value: unknown): DesktopScannerSample[] {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) fail('samples must be a list');
  if (value.length > MAX_SAMPLES) fail('too many samples');
  return value.map((item) => {
    if (!isPlainObject(item)) fail('sample must be an object');
    const key = text(item.key, 'sample key', 32);
    const at = item.at;
    if (typeof at !== 'number' || !Number.isFinite(at)) fail('sample time must be a number');
    return { key, at };
  });
}

export function validateBoolean(value: unknown, what: string): boolean {
  return bool(value, what);
}

export function validateDeviceName(value: unknown): string | undefined {
  if (value === undefined || value === null || value === '') return undefined;
  return text(value, 'printer name', 200);
}

function trimmedText(value: unknown, what: string, min: number, max: number): string {
  const v = text(value, what, max).trim();
  if (v.length < min) fail(`${what} is required`);
  return v;
}

export function validateSetupAdmin(value: unknown): SetupAdminInput {
  const raw = optionalObject(value, 'account');
  const ownerUsername = trimmedText(raw.ownerUsername, 'username', 3, 60);
  if (!/^[a-zA-Z0-9_.-]+$/.test(ownerUsername)) failWith('setup_username_charset', {}, 'username may use letters, digits, dot, dash and underscore only');
  const ownerPassword = text(raw.ownerPassword, 'password', 120);
  if (ownerPassword.length < 8) failWith('setup_password_short', { min: 8 }, 'password must be at least 8 characters');
  if (ownerPassword.toLowerCase() === ownerUsername.toLowerCase()) failWith('setup_password_is_username', {}, 'password must not be the username');
  const pharmacyNameAr = trimmedText(raw.pharmacyNameAr, 'pharmacy name', 1, 120);
  const branchNameAr = trimmedText(raw.branchNameAr, 'branch name', 1, 120);
  const ownerFullNameAr = trimmedText(raw.ownerFullNameAr, 'owner name', 1, 120);
  const optional = (v: unknown, fallback: string, what: string): string => {
    const t = typeof v === 'string' ? v.trim() : '';
    return t === '' ? fallback : text(t, what, 120);
  };
  return {
    pharmacyNameAr,
    pharmacyNameEn: optional(raw.pharmacyNameEn, pharmacyNameAr, 'pharmacy name (English)'),
    branchNameAr,
    branchNameEn: optional(raw.branchNameEn, branchNameAr, 'branch name (English)'),
    ownerUsername,
    ownerFullNameAr,
    ownerFullNameEn: optional(raw.ownerFullNameEn, ownerFullNameAr, 'owner name (English)'),
    ownerPassword,
  };
}

export function validateSetupInput(value: unknown): SetupCompleteInput {
  const raw = optionalObject(value, 'setup');
  const mode = oneOf(raw.mode, ['local', 'lan'] as const, 'mode');
  const lanServerUrl = mode === 'lan' ? validateServerUrlArg(raw.lanServerUrl) : '';
  const backupRaw = optionalObject(raw.backup, 'backup');
  const printerRaw = optionalObject(raw.printer, 'printer');
  const out: SetupCompleteInput = {
    mode,
    lanServerUrl,
    backup: {
      dir: validateFolderPath(backupRaw.dir ?? '', 'backup folder', true),
      enabled: bool(backupRaw.enabled ?? true, 'automatic backups'),
      intervalHours: int(backupRaw.intervalHours ?? 12, 'backup interval', 1, 168),
      keep: int(backupRaw.keep ?? 14, 'backups to keep', 3, 365),
      onExit: bool(backupRaw.onExit ?? true, 'backup on exit'),
    },
    printer: {
      name: text(printerRaw.name ?? '', 'printer name', 200).trim(),
      paperWidthMm: oneOf(printerRaw.paperWidthMm ?? 80, [58, 80] as const, 'paper width'),
      autoOpenCashDrawer: bool(printerRaw.autoOpenCashDrawer ?? false, 'cash drawer'),
    },
  };
  if (raw.admin !== undefined && raw.admin !== null) out.admin = validateSetupAdmin(raw.admin);
  return out;
}
