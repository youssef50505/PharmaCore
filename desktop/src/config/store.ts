import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { DesktopConfig, UserDataDirs, WindowBounds } from '../shared/types';

export const DEFAULT_CONFIG: DesktopConfig = {
  mode: 'local',
  lanServerUrl: 'http://192.168.1.100:8000',
  localPort: 18420,
  databaseUrl: '',
  printerName: '',
  silentPrint: false,
  paperWidthMm: 80,
  autoOpenCashDrawer: false,
  updateFeedUrl: '',
  backupDir: '',
  autoBackupEnabled: true,
  autoBackupIntervalHours: 12,
  autoBackupKeep: 14,
  backupOnExit: true,
};

export const DEFAULT_WINDOW_BOUNDS: WindowBounds = {
  width: 1400,
  height: 900,
  isMaximized: false,
};

function sanitizePort(value: unknown, fallback: number): number {
  const num = Number(value);
  if (Number.isInteger(num) && num >= 1025 && num <= 65535) {
    return num;
  }
  return fallback;
}

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const num = Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(max, Math.max(min, Math.round(num)));
}

export function normalizeConfig(raw: Partial<DesktopConfig> | null | undefined, base: DesktopConfig = DEFAULT_CONFIG): DesktopConfig {
  const input = raw && typeof raw === 'object' ? raw : {};
  const mode = (input.mode ?? base.mode) === 'lan' ? 'lan' : 'local';
  const paperWidthMm = (input.paperWidthMm ?? base.paperWidthMm) === 58 ? 58 : 80;
  const lanServerUrl = String(input.lanServerUrl ?? base.lanServerUrl)
    .trim()
    .replace(/\/+$/, '');
  const databaseUrl = String(input.databaseUrl ?? base.databaseUrl).trim();
  const printerName = String(input.printerName ?? base.printerName).trim();
  const updateFeedUrl = String(input.updateFeedUrl ?? base.updateFeedUrl).trim();

  return {
    mode,
    lanServerUrl: lanServerUrl || DEFAULT_CONFIG.lanServerUrl,
    localPort: sanitizePort(input.localPort ?? base.localPort, DEFAULT_CONFIG.localPort),
    databaseUrl,
    printerName,
    silentPrint: Boolean(input.silentPrint ?? base.silentPrint),
    paperWidthMm,
    autoOpenCashDrawer: Boolean(input.autoOpenCashDrawer ?? base.autoOpenCashDrawer),
    updateFeedUrl,
    backupDir: String(input.backupDir ?? base.backupDir ?? '').trim(),
    autoBackupEnabled: Boolean(input.autoBackupEnabled ?? base.autoBackupEnabled),
    autoBackupIntervalHours: clampInt(
      input.autoBackupIntervalHours ?? base.autoBackupIntervalHours,
      1,
      168,
      DEFAULT_CONFIG.autoBackupIntervalHours
    ),
    autoBackupKeep: clampInt(input.autoBackupKeep ?? base.autoBackupKeep, 3, 365, DEFAULT_CONFIG.autoBackupKeep),
    backupOnExit: Boolean(input.backupOnExit ?? base.backupOnExit),
  };
}

export function normalizeWindowBounds(raw: Partial<WindowBounds> | null | undefined): WindowBounds {
  const input = raw && typeof raw === 'object' ? raw : {};
  const width =
    typeof input.width === 'number' && Number.isFinite(input.width) && input.width >= 640
      ? Math.round(input.width)
      : DEFAULT_WINDOW_BOUNDS.width;
  const height =
    typeof input.height === 'number' && Number.isFinite(input.height) && input.height >= 480
      ? Math.round(input.height)
      : DEFAULT_WINDOW_BOUNDS.height;

  const bounds: WindowBounds = {
    width,
    height,
    isMaximized: Boolean(input.isMaximized),
  };

  if (typeof input.x === 'number' && Number.isFinite(input.x)) {
    bounds.x = Math.round(input.x);
  }
  if (typeof input.y === 'number' && Number.isFinite(input.y)) {
    bounds.y = Math.round(input.y);
  }

  return bounds;
}

/**
 * Atomically writes JSON by writing to a sibling temporary file and renaming over the target.
 */
export function atomicWriteJson(filePath: string, data: unknown): void {
  const dir = path.dirname(filePath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = `${filePath}.${process.pid}.${Date.now()}.tmp`;
  const serialized = JSON.stringify(data, null, 2);

  try {
    const fd = fs.openSync(tmpPath, 'w');
    try {
      fs.writeFileSync(fd, serialized, 'utf-8');
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fs.renameSync(tmpPath, filePath);
  } catch (err) {
    try {
      if (fs.existsSync(tmpPath)) {
        fs.unlinkSync(tmpPath);
      }
    } catch {
      // ignore cleanup errors
    }
    throw err;
  }
}

export class ConfigStore {
  private readonly userDataDir: string;

  constructor(userDataDir: string) {
    this.userDataDir = userDataDir;
  }

  getDefaultBackupDir(): string {
    return path.join(this.userDataDir, 'backups');
  }

  /**
   * Backups go to the folder chosen in setup when it can be used (an external drive that is unplugged must not stop
   * the app), otherwise to the default folder inside the app data directory.
   */
  getUserDataDirs(): UserDataDirs {
    const userData = this.userDataDir;
    const dataDir = path.join(userData, 'data');
    const logDir = path.join(userData, 'logs');
    const defaultBackupDir = this.getDefaultBackupDir();

    for (const dir of [userData, dataDir, defaultBackupDir, logDir]) {
      fs.mkdirSync(dir, { recursive: true });
    }

    let backupDir = defaultBackupDir;
    const chosen = this.readConfigFile(this.getConfigPath())?.backupDir;
    if (typeof chosen === 'string' && chosen.trim() !== '' && path.isAbsolute(chosen.trim())) {
      try {
        fs.mkdirSync(chosen.trim(), { recursive: true });
        fs.accessSync(chosen.trim(), fs.constants.W_OK);
        backupDir = chosen.trim();
      } catch {
        backupDir = defaultBackupDir;
      }
    }

    return { userData, dataDir, backupDir, logDir };
  }

  getConfigPath(): string {
    return path.join(this.userDataDir, 'desktop-config.json');
  }

  getWindowStatePath(): string {
    return path.join(this.userDataDir, 'window-state.json');
  }

  getConfigBackupPath(): string {
    return `${this.getConfigPath()}.bak`;
  }

  /** Reads and parses a config file. Returns null when the file is missing, unreadable, or not a JSON object. */
  private readConfigFile(filePath: string): Partial<DesktopConfig> | null {
    try {
      const parsed: unknown = JSON.parse(fs.readFileSync(filePath, 'utf-8'));
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as Partial<DesktopConfig>) : null;
    } catch {
      return null;
    }
  }

  /**
   * A damaged config must not silently turn a LAN counter into a local one (which would start an engine on an
   * empty database). Order: the config file, then the copy kept at the last save, then defaults. A damaged
   * file is renamed aside so it can be inspected, and `onRecover` says what happened.
   */
  loadConfig(onRecover?: (message: string) => void): DesktopConfig {
    const configPath = this.getConfigPath();
    if (!fs.existsSync(configPath)) {
      return { ...DEFAULT_CONFIG };
    }
    const main = this.readConfigFile(configPath);
    if (main) {
      return normalizeConfig(main, DEFAULT_CONFIG);
    }

    let quarantined = '';
    try {
      quarantined = `${configPath}.corrupt-${Date.now()}`;
      fs.renameSync(configPath, quarantined);
    } catch {
      quarantined = '';
    }
    const backup = this.readConfigFile(this.getConfigBackupPath());
    const where = quarantined ? ` The damaged file was kept as ${path.basename(quarantined)}.` : '';
    if (backup) {
      const restored = normalizeConfig(backup, DEFAULT_CONFIG);
      try {
        atomicWriteJson(configPath, restored);
      } catch {
        // still usable in memory
      }
      onRecover?.(`desktop-config.json was unreadable; restored the settings from the last save.${where}`);
      return restored;
    }
    onRecover?.(`desktop-config.json was unreadable and no earlier copy exists; using defaults.${where}`);
    return { ...DEFAULT_CONFIG };
  }

  saveConfig(partial: Partial<DesktopConfig>): DesktopConfig {
    const current = this.loadConfig();
    const next = normalizeConfig(partial, current);
    // Keep the previous good settings so a later damaged write can be undone.
    if (this.readConfigFile(this.getConfigPath())) {
      try {
        fs.copyFileSync(this.getConfigPath(), this.getConfigBackupPath());
      } catch {
        // a missing backup must not block saving
      }
    }
    atomicWriteJson(this.getConfigPath(), next);
    return next;
  }

  loadWindowBounds(): WindowBounds {
    try {
      const raw = fs.readFileSync(this.getWindowStatePath(), 'utf-8');
      const parsed = JSON.parse(raw) as Partial<WindowBounds>;
      return normalizeWindowBounds(parsed);
    } catch {
      return { ...DEFAULT_WINDOW_BOUNDS };
    }
  }

  saveWindowBounds(bounds: Partial<WindowBounds>): WindowBounds {
    const normalized = normalizeWindowBounds(bounds);
    atomicWriteJson(this.getWindowStatePath(), normalized);
    return normalized;
  }

  ensureSecretKey(dataDir?: string): string {
    const targetDataDir = dataDir ?? this.getUserDataDirs().dataDir;
    fs.mkdirSync(targetDataDir, { recursive: true });
    const keyFile = path.join(targetDataDir, '.secret_key');
    try {
      if (fs.existsSync(keyFile)) {
        const existing = fs.readFileSync(keyFile, 'utf-8').trim();
        if (existing.length >= 32) {
          return existing;
        }
      }
    } catch {
      // fall through to regenerate
    }

    const generated = crypto.randomBytes(48).toString('base64url');
    fs.writeFileSync(keyFile, generated, { mode: 0o600, encoding: 'utf-8' });
    return generated;
  }
}

export function getActiveApiTarget(cfg: DesktopConfig): string {
  if (cfg.mode === 'lan' && cfg.lanServerUrl) {
    return cfg.lanServerUrl;
  }
  return `http://127.0.0.1:${cfg.localPort}`;
}
