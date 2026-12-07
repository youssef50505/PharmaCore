import fs from 'node:fs';
import path from 'node:path';
import { BrowserWindow, powerMonitor, screen } from 'electron';
import { ConfigStore } from '../config/store';
import { IPC_CHANNELS } from '../shared/channels';
import { installCrashRecovery } from './crashRecovery';
import { VERSION_ARG_PREFIX } from '../shared/versionArg';
import { isAllowedExternalUrl } from '../security/navigation';
import { versionMismatchMessage } from '../server/versionGate';
import { DesktopEngineStatus, DesktopUpdateState, WindowBounds } from '../shared/types';

export { isAllowedExternalUrl };

export interface WindowManagerOptions {
  appVersion: string;
  configStore: ConfigStore;
  preloadPath: string;
  assetsDir: string;
  isQuitting: () => boolean;
  hasTray: () => boolean;
  /** Where renderer crashes and hangs are written; optional so tests can build a manager without a logger. */
  log?: (message: string) => void;
}

export class WindowManager {
  private win: BrowserWindow | null = null;
  private readonly opts: WindowManagerOptions;
  private showingSplash = true;
  private saveTimer: NodeJS.Timeout | null = null;
  private selfHealTimer: NodeJS.Timeout | null = null;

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
    try {
      const display =
        saved.x !== undefined && saved.y !== undefined
          ? screen.getDisplayMatching({
              x: saved.x,
              y: saved.y,
              width: saved.width,
              height: saved.height,
            })
          : screen.getPrimaryDisplay();
      const area = display.workArea;
      const clampedW = Math.min(saved.width, area.width);
      const clampedH = Math.min(saved.height, area.height);
      if (saved.x === undefined || saved.y === undefined) {
        return {
          width: clampedW,
          height: clampedH,
          isMaximized: saved.isMaximized,
        };
      }
      const visibleX = saved.x >= area.x - 100 && saved.x < area.x + area.width - 100;
      const visibleY = saved.y >= area.y - 50 && saved.y < area.y + area.height - 100;
      if (!visibleX || !visibleY) {
        return { width: clampedW, height: clampedH, isMaximized: saved.isMaximized };
      }
      return {
        x: Math.max(area.x, Math.min(saved.x, area.x + Math.max(0, area.width - clampedW))),
        y: Math.max(area.y, Math.min(saved.y, area.y + Math.max(0, area.height - clampedH))),
        width: clampedW,
        height: clampedH,
        isMaximized: saved.isMaximized,
      };
    } catch {
      // screen API fallback
      return saved;
    }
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
      minWidth: 760,
      minHeight: 540,
      title: 'PharmaCore ERP',
      icon,
      backgroundColor: '#061318',
      webPreferences: {
        preload: this.opts.preloadPath,
        // The window shows a web app, so it gets no Node.js and a sandboxed renderer. The preload is bundled into
        // one file (scripts/bundle-preload.mjs) because a sandboxed preload cannot require its sibling files.
        contextIsolation: true,
        nodeIntegration: false,
        nodeIntegrationInSubFrames: false,
        sandbox: true,
        webSecurity: true,
        allowRunningInsecureContent: false,
        webviewTag: false,
        navigateOnDragDrop: false,
        spellcheck: false,
        additionalArguments: [`${VERSION_ARG_PREFIX}${this.opts.appVersion}`],
      },
    });

    if (saved.isMaximized) {
      win.maximize();
    }

    if (this.opts.log) installCrashRecovery(win.webContents, { log: this.opts.log });

    // New windows, navigation and permissions are locked down for every web contents in security/install.ts.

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

    this.startSelfHealTimer(win);
    win.on('closed', () => {
      if (this.selfHealTimer) {
        clearInterval(this.selfHealTimer);
        this.selfHealTimer = null;
      }
      if (this.win === win) {
        this.win = null;
      }
    });

    this.win = win;
    return win;
  }

  /**
   * Self-healing renderer hygiene. Very long uptimes accumulate straggler-pinned GC pages in
   * the renderer (measured ~90KB per page mount under synthetic churn, see issue #745); a
   * reload clears them completely. Once a day during off-hours (02:00-05:00 local), if the
   * system has been idle for 30+ minutes, reload the renderer. Invisible to staff: the app
   * re-opens on the login screen of an unused PC. Disable with PHARMACORE_SELFHEAL_RELOAD=0.
   */
  private startSelfHealTimer(win: BrowserWindow): void {
    if (process.env.PHARMACORE_SELFHEAL_RELOAD === '0' || this.selfHealTimer) return;
    this.selfHealTimer = setInterval(() => {
      try {
        const hour = new Date().getHours();
        const idleSec = powerMonitor.getSystemIdleTime();
        if (hour >= 2 && hour < 5 && idleSec > 30 * 60 && !win.isDestroyed()) {
          this.opts.log?.(`self-heal: off-hours renderer reload (idle ${Math.round(idleSec / 60)}min)`);
          win.webContents.reload();
        }
      } catch {
        // Hygiene must never crash the shell.
      }
    }, 15 * 60 * 1000);
    this.selfHealTimer.unref();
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

  /** First-run setup wizard (a local page; the engine is not running yet). */
  async loadWizard(): Promise<void> {
    const win = this.createWindow();
    this.showingSplash = true;
    await win.loadFile(path.join(this.opts.assetsDir, 'setup-wizard.html'));
  }

  /** Full-page explanation when the engine cannot start; reads its content from the engine status. */
  async loadEngineError(): Promise<void> {
    const win = this.createWindow();
    this.showingSplash = true;
    await win.loadFile(path.join(this.opts.assetsDir, 'engine-error.html'));
  }

  /** The address of the page currently shown, to avoid reloading the same local page on every status change. */
  get currentUrl(): string {
    const win = this.window;
    return win ? win.webContents.getURL() : '';
  }

  /**
   * The POS is refused: this terminal and the server are not on the same build. The page carries the numbers as
   * query parameters, so it needs no IPC and can be rendered on its own.
   */
  async loadVersionMismatch(serverVersion: string | null, clientVersion: string): Promise<void> {
    const win = this.createWindow();
    this.showingSplash = true;
    await win.loadFile(path.join(this.opts.assetsDir, 'version-mismatch.html'), {
      query: {
        message: versionMismatchMessage(serverVersion, clientVersion),
        server: serverVersion ?? '',
        client: clientVersion,
      },
    });
  }

  async loadApp(loopbackPort: number): Promise<void> {
    const win = this.createWindow();
    this.showingSplash = false;
    await win.loadURL(`http://127.0.0.1:${loopbackPort}/`);
  }

  sendUpdateState(state: DesktopUpdateState): void {
    const win = this.window;
    if (!win) return;
    try {
      win.webContents.send(IPC_CHANNELS.UPDATE_STATE_CHANGED, state);
    } catch {
      // ignore if renderer is navigating
    }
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
