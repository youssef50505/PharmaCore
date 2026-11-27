import fs from 'node:fs';
import { Menu, Tray, nativeImage, shell } from 'electron';
import { DesktopEngineStatus, UserDataDirs } from '../shared/types';
import { formatErrorDetail, formatStatusLabel } from './statusLabels';

export interface TrayManagerOptions {
  iconPath: string;
  getDirs: () => UserDataDirs;
  onOpenWindow: () => void;
  onNavigatePos: () => void;
  onRestartEngine: () => void;
  onQuit: () => void;
}

export class TrayManager {
  private tray: Tray | null = null;
  private readonly opts: TrayManagerOptions;
  private lastStatus: DesktopEngineStatus = {
    state: 'starting',
    mode: 'local',
    apiUrl: '',
    restarts: 0,
    version: '2.0.0',
    isPackaged: false,
  };

  constructor(options: TrayManagerOptions) {
    this.opts = options;
  }

  get active(): boolean {
    return this.tray !== null;
  }

  init(): void {
    if (this.tray) return;
    try {
      const icon = fs.existsSync(this.opts.iconPath)
        ? nativeImage.createFromPath(this.opts.iconPath)
        : nativeImage.createEmpty();
      this.tray = new Tray(icon);
      this.tray.setToolTip('PharmaCore ERP Desktop');
      this.tray.on('double-click', () => this.opts.onOpenWindow());
      this.refreshMenu();
    } catch {
      // Tray is optional on headless Linux/CI environments
      this.tray = null;
    }
  }

  updateStatus(status: DesktopEngineStatus): void {
    this.lastStatus = { ...status };
    if (this.tray) {
      this.tray.setToolTip(`PharmaCore ERP — ${status.state.toUpperCase()}`);
      this.refreshMenu();
    }
  }

  private refreshMenu(): void {
    if (!this.tray) return;
    const dirs = this.opts.getDirs();
    const menu = Menu.buildFromTemplate([
      {
        label: 'فتح فارما كور / Open PharmaCore',
        click: () => this.opts.onOpenWindow(),
      },
      {
        label: 'نقطة البيع / POS (Ctrl+1)',
        click: () => {
          this.opts.onOpenWindow();
          this.opts.onNavigatePos();
        },
      },
      { type: 'separator' },
      {
        label: formatStatusLabel(this.lastStatus),
        enabled: false,
      },
      ...(formatErrorDetail(this.lastStatus)
        ? [{ label: formatErrorDetail(this.lastStatus) as string, enabled: false }]
        : []),
      {
        label: 'إعادة تشغيل المحرك / Restart Engine',
        click: () => this.opts.onRestartEngine(),
      },
      { type: 'separator' },
      {
        label: 'مجلد النسخ الاحتياطي / Backups Folder',
        click: () => {
          void shell.openPath(dirs.backupDir);
        },
      },
      {
        label: 'مجلد السجلات / Logs Folder',
        click: () => {
          void shell.openPath(dirs.logDir);
        },
      },
      { type: 'separator' },
      {
        label: 'إغلاق نهائي / Quit',
        click: () => this.opts.onQuit(),
      },
    ]);
    this.tray.setContextMenu(menu);
  }

  destroy(): void {
    if (this.tray) {
      this.tray.destroy();
      this.tray = null;
    }
  }
}
