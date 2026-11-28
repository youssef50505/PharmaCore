import { describe, expect, it, afterEach, vi } from 'vitest';
import {
  buildThermalReceiptDocument,
  DesktopBridge,
  getDesktopBridge,
  isDesktopApp,
} from '@/shared/lib/desktop';

function makeMockBridge(overrides: Partial<DesktopBridge> = {}): DesktopBridge {
  return {
    isDesktop: true,
    platform: 'win32',
    appVersion: '2.0.0',
    getConfig: vi.fn(async () => ({
      mode: 'local',
      lanServerUrl: 'http://127.0.0.1:8000',
      localPort: 18420,
      databaseUrl: '',
      printerName: 'XP-80C',
      silentPrint: true,
      paperWidthMm: 80,
      autoOpenCashDrawer: true,
      updateFeedUrl: '',
    })),
    saveConfig: vi.fn(async (p) => ({
      mode: p.mode || 'local',
      lanServerUrl: p.lanServerUrl || '',
      localPort: p.localPort || 18420,
      databaseUrl: p.databaseUrl || '',
      printerName: p.printerName || '',
      silentPrint: !!p.silentPrint,
      paperWidthMm: p.paperWidthMm || 80,
      autoOpenCashDrawer: !!p.autoOpenCashDrawer,
      updateFeedUrl: p.updateFeedUrl || '',
    })),
    getStatus: vi.fn(async () => ({
      state: 'running',
      mode: 'local',
      apiUrl: 'http://127.0.0.1:18420',
      pid: 4321,
      restarts: 0,
      version: '2.0.0',
      isPackaged: true,
    })),
    listPrinters: vi.fn(async () => [
      { name: 'XP-80C', displayName: 'Xprinter XP-80C', isDefault: true, status: 0 },
    ]),
    printSilent: vi.fn(async () => ({ ok: true })),
    printReceiptHtml: vi.fn(async () => ({ ok: true })),
    printTestReceipt: vi.fn(async () => ({ ok: true })),
    openCashDrawer: vi.fn(async () => ({ ok: true })),
    openPath: vi.fn(async () => ({ ok: true })),
    getLogs: vi.fn(async () => ({ ok: true, content: '[INFO] Ready', path: 'C:\\logs\\backend.log' })),
    listLocalBackups: vi.fn(async () => [
      { name: 'pharmacore-2026-11-27.db', sizeBytes: 1048576, modifiedAt: '2026-11-27T10:00:00Z' },
    ]),
    exportBackupToDisk: vi.fn(async () => ({ ok: true, savedTo: 'E:\\pharmacore-2026-11-27.db' })),
    checkConnection: vi.fn(async () => ({ ok: true, latencyMs: 5 })),
    discoverLanServers: vi.fn(async () => [{ url: 'http://192.168.1.10:8000', latencyMs: 12, system: 'PharmaCore' }]),
    restartBackend: vi.fn(async () => ({ ok: true })),
    checkForUpdates: vi.fn(async () => ({
      checked: true,
      currentVersion: '2.0.0',
      latestVersion: '2.0.0',
      updateAvailable: false,
    })),
    onStatusChange: vi.fn(() => () => {}),
    onNavigate: vi.fn(() => () => {}),
    ...overrides,
  };
}

describe('desktop bridge detection & v2 IPC contract', () => {
  afterEach(() => {
    delete window.pharmacoreDesktop;
  });

  it('returns null / false in web browser environments', () => {
    expect(isDesktopApp()).toBe(false);
    expect(getDesktopBridge()).toBeNull();
  });

  it('exposes the full v2 Electron IPC bridge when window.pharmacoreDesktop is injected', async () => {
    const mock = makeMockBridge();
    window.pharmacoreDesktop = mock;

    const bridge = getDesktopBridge();
    expect(isDesktopApp()).toBe(true);
    expect(bridge).not.toBeNull();
    expect(bridge?.platform).toBe('win32');
    expect(bridge?.appVersion).toBe('2.0.0');

    const status = await bridge!.getStatus();
    expect(status.state).toBe('running');
    expect(status.pid).toBe(4321);

    const servers = await bridge!.discoverLanServers();
    expect(servers).toHaveLength(1);
    expect(servers[0].url).toBe('http://192.168.1.10:8000');

    const drawerRes = await bridge!.openCashDrawer('XP-80C');
    expect(drawerRes.ok).toBe(true);

    const htmlPrintRes = await bridge!.printReceiptHtml('<div>INV-1</div>', {
      deviceName: 'XP-80C',
      paperWidthMm: 80,
      openDrawer: true,
    });
    expect(htmlPrintRes.ok).toBe(true);

    const logs = await bridge!.getLogs('backend', 120);
    expect(logs.content).toContain('[INFO] Ready');

    const updates = await bridge!.checkForUpdates();
    expect(updates.checked).toBe(true);
    expect(updates.updateAvailable).toBe(false);
  });
});

describe('buildThermalReceiptDocument', () => {
  it('wraps Arabic RTL HTML in a crisp 80mm (76mm printable) self-contained thermal stylesheet', () => {
    const doc = buildThermalReceiptDocument('<div>فاتورة #1001</div>', 'ar', 80);
    expect(doc).toContain('<html lang="ar" dir="rtl">');
    expect(doc).toContain('@page { size: 80mm auto; margin: 0; }');
    expect(doc).toContain('width: 76mm;');
    expect(doc).toContain('background: #ffffff;');
    expect(doc).toContain('color: #000000;');
    expect(doc).toContain("'Cairo'");
    expect(doc).toContain('<div>فاتورة #1001</div>');
  });

  it('wraps English LTR HTML in a crisp 58mm (54mm printable) self-contained thermal stylesheet', () => {
    const doc = buildThermalReceiptDocument('<div>INV-2026-009</div>', 'en', 58);
    expect(doc).toContain('<html lang="en" dir="ltr">');
    expect(doc).toContain('@page { size: 58mm auto; margin: 0; }');
    expect(doc).toContain('width: 54mm;');
    expect(doc).toContain('<div>INV-2026-009</div>');
  });
});
