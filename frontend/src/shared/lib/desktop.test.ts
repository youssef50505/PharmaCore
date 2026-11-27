import { describe, expect, it, afterEach } from 'vitest';
import { getDesktopBridge, isDesktopApp } from '@/shared/lib/desktop';

describe('desktop bridge detection', () => {
  afterEach(() => {
    delete window.pharmacoreDesktop;
  });

  it('returns null / false in web browser environments', () => {
    expect(isDesktopApp()).toBe(false);
    expect(getDesktopBridge()).toBeNull();
  });

  it('exposes the Electron IPC bridge when window.pharmacoreDesktop is injected', () => {
    window.pharmacoreDesktop = {
      isDesktop: true,
      platform: 'win32',
      getConfig: async () => ({
        mode: 'local',
        lanServerUrl: 'http://127.0.0.1:8000',
        localPort: 18420,
        databaseUrl: '',
        printerName: '',
        silentPrint: false,
        paperWidthMm: 80,
      }),
      saveConfig: async (p) => ({
        mode: p.mode || 'local',
        lanServerUrl: p.lanServerUrl || '',
        localPort: 18420,
        databaseUrl: '',
        printerName: '',
        silentPrint: !!p.silentPrint,
        paperWidthMm: 80,
      }),
      listPrinters: async () => [],
      printSilent: async () => ({ ok: true }),
      openPath: async () => ({ ok: true }),
      checkConnection: async () => ({ ok: true, latencyMs: 5 }),
      restartBackend: async () => ({ ok: true }),
    };
    expect(isDesktopApp()).toBe(true);
    expect(getDesktopBridge()?.platform).toBe('win32');
  });
});
