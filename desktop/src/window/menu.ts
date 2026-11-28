import { Menu, MenuItemConstructorOptions, app, dialog, shell } from 'electron';
import { DesktopEngineStatus, DesktopUpdateInfo, UserDataDirs } from '../shared/types';

export interface AppMenuOptions {
  getDirs: () => UserDataDirs;
  getStatus: () => DesktopEngineStatus;
  onNavigate: (page: string) => void;
  onExportBackup: () => Promise<{ ok: boolean; savedTo?: string; error?: string }>;
  onPrintTestReceipt: () => Promise<{ ok: boolean; error?: string }>;
  onOpenCashDrawer: () => Promise<{ ok: boolean; error?: string }>;
  onRestartEngine: () => Promise<{ ok: boolean; error?: string }>;
  onCheckUpdates: () => Promise<DesktopUpdateInfo>;
  onBackupNow: () => Promise<{ ok: boolean; file?: string; error?: string; skipped?: string }>;
  /** DevTools give full access to the page and the bridge, so they exist in development builds only. */
  allowDevTools: boolean;
  onQuit: () => void;
}

export function setupApplicationMenu(options: AppMenuOptions): Menu {
  const dirs = options.getDirs();

  const template: MenuItemConstructorOptions[] = [
    {
      label: 'الملف / File',
      submenu: [
        {
          label: 'تصدير نسخة احتياطية / Export Backup...',
          accelerator: 'CmdOrCtrl+Shift+B',
          click: () => {
            void options.onExportBackup();
          },
        },
        {
          label: 'نسخة احتياطية الآن / Back Up Now',
          click: async () => {
            const res = await options.onBackupNow();
            void dialog.showMessageBox({
              type: res.ok ? 'info' : 'error',
              title: 'PharmaCore',
              message: res.ok ? `تم إنشاء نسخة احتياطية والتحقق منها / Backup created and verified\n${res.file ?? ''}` : `تعذر إنشاء النسخة / Backup failed\n${res.error ?? res.skipped ?? ''}`,
            });
          },
        },
        {
          label: 'مجلد النسخ الاحتياطي / Backups Folder',
          click: () => {
            void shell.openPath(options.getDirs().backupDir);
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
          label: 'خروج / Quit',
          accelerator: 'CmdOrCtrl+Q',
          click: () => options.onQuit(),
        },
      ],
    },
    {
      label: 'التنقل / Navigation',
      submenu: [
        {
          label: 'نقطة البيع / Point of Sale',
          accelerator: 'CmdOrCtrl+1',
          click: () => options.onNavigate('pos'),
        },
        {
          label: 'لوحة التحكم / Dashboard',
          accelerator: 'CmdOrCtrl+2',
          click: () => options.onNavigate('dashboard'),
        },
        {
          label: 'الأدوية / Medicines',
          accelerator: 'CmdOrCtrl+3',
          click: () => options.onNavigate('medicines'),
        },
        {
          label: 'المخزون / Inventory',
          accelerator: 'CmdOrCtrl+4',
          click: () => options.onNavigate('inventory'),
        },
        {
          label: 'العملاء / Customers',
          accelerator: 'CmdOrCtrl+5',
          click: () => options.onNavigate('customers'),
        },
        {
          label: 'التقارير / Reports',
          accelerator: 'CmdOrCtrl+6',
          click: () => options.onNavigate('reports'),
        },
        {
          label: 'الورديات / Shifts',
          accelerator: 'CmdOrCtrl+7',
          click: () => options.onNavigate('shifts'),
        },
        { type: 'separator' },
        {
          label: 'الإعدادات / Settings',
          accelerator: 'CmdOrCtrl+,',
          click: () => options.onNavigate('settings'),
        },
      ],
    },
    {
      label: 'العرض / View',
      submenu: [
        { label: 'إعادة تحميل / Reload', role: 'reload' },
        { label: 'إعادة تحميل كاملة / Force Reload', role: 'forceReload' },
        { type: 'separator' },
        { label: 'تكبير / Zoom In', role: 'zoomIn' },
        { label: 'تصغير / Zoom Out', role: 'zoomOut' },
        { label: 'الحجم الافتراضي / Reset Zoom', role: 'resetZoom' },
        { type: 'separator' },
        { label: 'ملء الشاشة / Toggle Fullscreen', role: 'togglefullscreen' },
        ...(options.allowDevTools ? [{ label: 'أدوات المطور / Toggle DevTools', role: 'toggleDevTools' } as MenuItemConstructorOptions] : []),
      ],
    },
    {
      label: 'أدوات / Tools',
      submenu: [
        {
          label: 'طباعة إيصال تجريبي / Print Test Receipt',
          click: async () => {
            const res = await options.onPrintTestReceipt();
            if (!res.ok) {
              void dialog.showMessageBox({
                type: 'warning',
                title: 'PharmaCore Print Test',
                message: 'تعذر طباعة الإيصال التجريبي / Test receipt print failed',
                detail: res.error || '',
              });
            }
          },
        },
        {
          label: 'فتح درج النقدية / Open Cash Drawer',
          accelerator: 'CmdOrCtrl+Shift+D',
          click: async () => {
            const res = await options.onOpenCashDrawer();
            if (!res.ok) {
              void dialog.showMessageBox({
                type: 'warning',
                title: 'PharmaCore Cash Drawer',
                message: 'تعذر فتح درج النقدية / Cash drawer command failed',
                detail: res.error || '',
              });
            }
          },
        },
        { type: 'separator' },
        {
          label: 'إعادة تشغيل المحرك المحلي / Restart Local Engine',
          click: () => {
            void options.onRestartEngine();
          },
        },
        {
          label: 'مجلد البيانات / Data Folder',
          click: () => {
            void shell.openPath(dirs.dataDir);
          },
        },
      ],
    },
    {
      label: 'مساعدة / Help',
      submenu: [
        {
          label: 'التحقق من التحديثات / Check for Updates',
          click: async () => {
            const info = await options.onCheckUpdates();
            if (info.updateAvailable && info.latestVersion) {
              const choice = await dialog.showMessageBox({
                type: 'info',
                title: 'تحديث متاح / Update Available',
                message: `يتوفر إصدار جديد: v${info.latestVersion} (الحالي: v${info.currentVersion})`,
                detail: info.notes || '',
                buttons: info.releaseUrl ? ['فتح صفحة التحميل / Open Release', 'إغلاق / Close'] : ['حسناً / OK'],
              });
              if (info.releaseUrl && choice.response === 0) {
                void shell.openExternal(info.releaseUrl);
              }
            } else {
              void dialog.showMessageBox({
                type: info.error ? 'warning' : 'info',
                title: 'التحديثات / Updates',
                message: info.error
                  ? 'تعذر التحقق من التحديثات / Update check failed'
                  : `أنت تستخدم أحدث إصدار (v${info.currentVersion}) / You are up to date`,
                detail: info.error || info.notes || '',
              });
            }
          },
        },
        { type: 'separator' },
        {
          label: 'حول فارما كور / About PharmaCore ERP',
          click: () => {
            const status = options.getStatus();
            void dialog.showMessageBox({
              type: 'info',
              title: 'PharmaCore ERP Desktop',
              message: `PharmaCore ERP v${app.getVersion()}`,
              detail: [
                `Mode: ${status.mode.toUpperCase()} (${status.state})`,
                `API Target: ${status.apiUrl}`,
                `Electron: ${process.versions.electron} · Node: ${process.versions.node}`,
                `Data Dir: ${dirs.userData}`,
              ].join('\n'),
            });
          },
        },
      ],
    },
  ];

  const menu = Menu.buildFromTemplate(template);
  Menu.setApplicationMenu(menu);
  return menu;
}
