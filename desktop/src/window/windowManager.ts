import fs from 'node:fs';
import path from 'node:path';
import { BrowserWindow, screen, shell } from 'electron';
import { ConfigStore } from '../config/store';
import { IPC_CHANNELS } from '../shared/channels';
import { DesktopEngineStatus, WindowBounds } from '../shared/types';

export interface WindowManagerOptions {
  configStore: ConfigStore;
  preloadPath: string;
  assetsDir: string;
  isQuitting: () => boolean;
  hasTray: () => boolean;
}

const ALLOWED_EXTERNAL_HOSTS = new Set(['wa.me', 'api.whatsapp.com']);

export function isAllowedExternalUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== 'https:') return false;
    return ALLOWED_EXTERNAL_HOSTS.has(parsed.hostname.toLowerCase());
  } catch {
    return false;
  }
}

export class WindowManager {
  private win: BrowserWindow | null = null;
  private readonly opts: WindowManagerOptions;
  private showingSplash = true;
  private saveTimer: NodeJS.Timeout | null = null;

  constructor(options: WindowManagerOptions) {
    this.opts = options;
  }

  get window(): BrowserWindow | null {
    return this.win && !this.win.isDestroyed() ? this.win : null;
  }

  get isShowingSplash(): boolean {
    return this.showingSplash;
  }

  private resolveIconPath(): string | undefined {
    const preferred =
      process.platform === 'win32'
        ? path.join(this.opts.assetsDir, 'icon.ico')
        : path.join(this.opts.assetsDir, 'icon.png');
    if (fs.existsSync(preferred)) return preferred;
    const fallback = path.join(this.opts.assetsDir, 'icon.png');
    return fs.existsSync(fallback) ? fallback : undefined;
  }

  private resolveVisibleBounds(saved: WindowBounds): WindowBounds {
    if (saved.x === undefined || saved.y === undefined) {
      return saved;
    }
    try {
      const display = screen.getDisplayMatching({
        x: saved.x,
        y: saved.y,
        width: saved.width,
        height: saved.height,
      });
      const area = display.workArea;
      const visibleX = saved.x >= area.x - 100 && saved.x < area.x + area.width - 100;
      const visibleY = saved.y >= area.y - 50 && saved.y < area.y + area.height - 100;
      if (!visibleX || !visibleY) {
        return { width: saved.width, height: saved.height, isMaximized: saved.isMaximized };
      }
    } catch {
      // screen API fallback
    }
    return saved;
  }

  private scheduleSaveBounds(): void {
    if (this.saveTimer) {
      clearTimeout(this.saveTimer);
    }
    this.saveTimer = setTimeout(() => {
      this.saveTimer = null;
      this.persistBoundsNow();
    }, 300);
  }

  private persistBoundsNow(): void {
    const win = this.window;
    if (!win) return;
    try {
      const isMaximized = win.isMaximized();
      const bounds = isMaximized ? win.getNormalBounds() : win.getBounds();
      this.opts.configStore.saveWindowBounds({
        x: bounds.x,
        y: bounds.y,
        width: bounds.width,
        height: bounds.height,
        isMaximized,
      });
    } catch {
      // ignore window persistence failures during shutdown
    }
  }

  createWindow(): BrowserWindow {
    if (this.window) {
      return this.window;
    }

    const saved = this.resolveVisibleBounds(this.opts.configStore.loadWindowBounds());
    const icon = this.resolveIconPath();

    const win = new BrowserWindow({
      x: saved.x,
      y: saved.y,
      width: saved.width,
      height: saved.height,
      minWidth: 1024,
      minHeight: 700,
      title: 'PharmaCore ERP',
      icon,
      backgroundColor: '#061318',
      webPreferences: {
        preload: this.opts.preloadPath,
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: false,
      },
    });

    if (saved.isMaximized) {
      win.maximize();
    }

    win.webContents.setWindowOpenHandler(({ url }) => {
      if (isAllowedExternalUrl(url)) {
        void shell.openExternal(url);
      }
      return { action: 'deny' };
    });

    win.webContents.on('will-navigate', (event, targetUrl) => {
          try {
            const parsed = new URL(targetUrl);
            if (parsed.protocol === 'http:' && parsed.hostname === '127.0.0.1') {
              return;
            }
          } catch {
            // malformed URL — block
          }
          if (targetUrl.startsWith('file://')) {
            return;
          }
          event.preventDefault();
          if (isAllowedExternalUrl(targetUrl)) {
            void shell.openExternal(targetUrl);
          }
        });

    win.on('resize', () => this.scheduleSaveBounds());
    win.on('move', () => this.scheduleSaveBounds());
    win.on('maximize', () => this.scheduleSaveBounds());
    win.on('unmaximize', () => this.scheduleSaveBounds());

    win.on('close', (event) => {
      this.persistBoundsNow();
      if (!this.opts.isQuitting() && this.opts.hasTray()) {
        event.preventDefault();
        win.hide();
      }
    });

    win.on('closed', () => {
      if (this.win === win) {
        this.win = null;
      }
    });

    this.win = win;
    return win;
  }

  async loadSplash(initialStatus?: DesktopEngineStatus): Promise<void> {
    const win = this.createWindow();
    this.showingSplash = true;
    const splashPath = path.join(this.opts.assetsDir, 'splash.html');
    await win.loadFile(splashPath);
    if (initialStatus) {
      this.sendStatus(initialStatus);
    }
  }

  async loadApp(loopbackPort: number): Promise<void> {
    const win = this.createWindow();
    this.showingSplash = false;
    await win.loadURL(`http://127.0.0.1:${loopbackPort}/`);
  }

  sendStatus(status: DesktopEngineStatus): void {
    const win = this.window;
    if (!win) return;
    try {
      win.webContents.send(IPC_CHANNELS.STATUS_CHANGED, status);
    } catch {
      // ignore if renderer is navigating
    }
  }

  navigate(page: string): void {
    const win = this.window;
    if (!win) return;
    try {
      win.webContents.send(IPC_CHANNELS.NAVIGATE, page);
    } catch {
      // ignore if renderer is navigating
    }
  }

  showAndFocus(): void {
    const win = this.window;
    if (!win) return;
    if (!win.isVisible()) win.show();
    if (win.isMinimized()) win.restore();
    win.focus();
  }
}
