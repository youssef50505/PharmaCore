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

  getUserDataDirs(): UserDataDirs {
    const userData = this.userDataDir;
    const dataDir = path.join(userData, 'data');
    const backupDir = path.join(userData, 'backups');
    const logDir = path.join(userData, 'logs');

    for (const dir of [userData, dataDir, backupDir, logDir]) {
      fs.mkdirSync(dir, { recursive: true });
    }

    return { userData, dataDir, backupDir, logDir };
  }

  getConfigPath(): string {
    return path.join(this.userDataDir, 'desktop-config.json');
  }

  getWindowStatePath(): string {
    return path.join(this.userDataDir, 'window-state.json');
  }

  loadConfig(): DesktopConfig {
    try {
      const raw = fs.readFileSync(this.getConfigPath(), 'utf-8');
      const parsed = JSON.parse(raw) as Partial<DesktopConfig>;
      return normalizeConfig(parsed, DEFAULT_CONFIG);
    } catch {
      return { ...DEFAULT_CONFIG };
    }
  }

  saveConfig(partial: Partial<DesktopConfig>): DesktopConfig {
    const current = this.loadConfig();
    const next = normalizeConfig(partial, current);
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
