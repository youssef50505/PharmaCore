import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { DesktopControlPanel } from '@/modules/platform/components/DesktopControlPanel';
import { DesktopBridge, DesktopConfig, DesktopEngineStatus } from '@/shared/lib/desktop';

function createDesktopMock(overrides: Partial<DesktopBridge> = {}): DesktopBridge {
  let currentCfg: DesktopConfig = {
    mode: 'local',
    lanServerUrl: 'http://192.168.1.20:8000',
    localPort: 18420,
    databaseUrl: '',
    printerName: 'XP-80C',
    silentPrint: true,
    paperWidthMm: 80,
    autoOpenCashDrawer: true,
    updateFeedUrl: '',
  };

  const currentStatus: DesktopEngineStatus = {
    state: 'running',
    mode: 'local',
    apiUrl: 'http://127.0.0.1:18420',
    pid: 9876,
    restarts: 0,
    version: '2.0.0',
    isPackaged: true,
  };

  return {
    isDesktop: true,
    platform: 'win32',
    appVersion: '2.0.0',
    getConfig: vi.fn(async () => ({ ...currentCfg })),
    saveConfig: vi.fn(async (partial) => {
      currentCfg = { ...currentCfg, ...partial };
      return { ...currentCfg };
    }),
    getStatus: vi.fn(async () => ({ ...currentStatus })),
    listPrinters: vi.fn(async () => [
      { name: 'XP-80C', displayName: 'Xprinter XP-80C', isDefault: true, status: 0 },
      { name: 'EPSON-TM', displayName: 'Epson TM-T20III', isDefault: false, status: 0 },
    ]),
    printSilent: vi.fn(async () => ({ ok: true })),
    printReceiptHtml: vi.fn(async () => ({ ok: true })),
    printTestReceipt: vi.fn(async () => ({ ok: true })),
    openCashDrawer: vi.fn(async () => ({ ok: true })),
    openPath: vi.fn(async () => ({ ok: true })),
    getLogs: vi.fn(async (target) => ({
      ok: true,
      content: target === 'backend' ? '[BACKEND] Uvicorn running on 127.0.0.1:18420' : '[DESKTOP] Electron shell ready',
      path: `C:\\PharmaCore\\logs\\${target}.log`,
    })),
    listLocalBackups: vi.fn(async () => [
      { name: 'pharmacore-2026-11-27.db', sizeBytes: 2_097_152, modifiedAt: '2026-11-27T08:30:00Z' },
    ]),
    exportBackupToDisk: vi.fn(async () => ({ ok: true, savedTo: 'E:\\USB\\pharmacore-2026-11-27.db' })),
    checkConnection: vi.fn(async () => ({ ok: true, latencyMs: 14 })),
    discoverLanServers: vi.fn(async () => [
      { url: 'http://192.168.1.50:8000', latencyMs: 8, system: 'PharmaCore Main' },
    ]),
    restartBackend: vi.fn(async () => ({ ok: true })),
    checkForUpdates: vi.fn(async () => ({
      checked: true,
      currentVersion: '2.0.0',
      latestVersion: '2.1.0',
      updateAvailable: true,
      releaseUrl: 'https://releases.pharmacore.local/v2.1.0',
      notes: 'Thermal printer reliability fixes',
    })),
    onStatusChange: vi.fn(() => () => {}),
    onNavigate: vi.fn(() => () => {}),
    ...overrides,
  };
}

describe('DesktopControlPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete window.pharmacoreDesktop;
  });

  afterEach(() => {
    delete window.pharmacoreDesktop;
    vi.restoreAllMocks();
  });

  it('renders nothing in web browser mode when pharmacoreDesktop is absent', () => {
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    expect(screen.queryByTestId('desktop-control-panel')).not.toBeInTheDocument();
  });

  it('supports LAN auto-discovery, connection test, thermal test print, cash drawer kick, live log viewer, backup export, and update check', async () => {
    const bridge = createDesktopMock();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );

    // Live Engine Status Header
    expect(await screen.findByText('Desktop Control Center')).toBeInTheDocument();
    expect(screen.getByText('v2.0.0')).toBeInTheDocument();
    expect(screen.getByTestId('desktop-engine-state')).toHaveTextContent('Running');
    expect(screen.getByText('http://127.0.0.1:18420')).toBeInTheDocument();
    expect(screen.getByText('9876')).toBeInTheDocument();

    // Restart Engine button
    await user.click(screen.getByRole('button', { name: /Restart Engine/i }));
    expect(bridge.restartBackend).toHaveBeenCalledTimes(1);

    // Switch to LAN mode & run Auto-Discover LAN Servers
    await user.selectOptions(screen.getByLabelText(/Deployment Mode/i), 'lan');
    await user.click(screen.getByRole('button', { name: /Auto-Discover LAN Servers/i }));
    expect(bridge.discoverLanServers).toHaveBeenCalledTimes(1);

    const discoveredBtn = await screen.findByRole('button', { name: /192\.168\.1\.50:8000/i });
    await user.click(discoveredBtn);
    expect(screen.getByDisplayValue('http://192.168.1.50:8000')).toBeInTheDocument();

    // Test Connection on selected LAN server
    await user.click(screen.getByRole('button', { name: /Test Connection/i }));
    expect(bridge.checkConnection).toHaveBeenCalledWith('http://192.168.1.50:8000');
    expect(await screen.findByText(/Connected \(14 ms\)/i)).toBeInTheDocument();

    // Thermal Printer: switch to 58mm, Print Test Receipt, and Open Cash Drawer
    await user.selectOptions(screen.getByLabelText(/Paper Width/i), '58');
    await user.click(screen.getByRole('button', { name: /Print Test Receipt/i }));
    expect(bridge.printTestReceipt).toHaveBeenCalledWith({
      deviceName: 'XP-80C',
      paperWidthMm: 58,
    });

    await user.click(screen.getByRole('button', { name: /Open Cash Drawer/i }));
    expect(bridge.openCashDrawer).toHaveBeenCalledWith('XP-80C');

    // Save desktop settings
    await user.click(screen.getByRole('button', { name: /Save Desktop Settings/i }));
    await waitFor(() => expect(bridge.saveConfig).toHaveBeenCalledTimes(1));

    // Export Latest Backup & open folder paths
    await user.click(screen.getByRole('button', { name: /Export Latest Backup/i }));
    expect(bridge.exportBackupToDisk).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: /Open Data Folder/i }));
    expect(bridge.openPath).toHaveBeenCalledWith('data');

    // Check for Updates
    await user.click(screen.getByRole('button', { name: /Check for Updates/i }));
    expect(bridge.checkForUpdates).toHaveBeenCalledTimes(1);
    const updateCard = await screen.findByTestId('desktop-update-result');
    expect(updateCard).toHaveTextContent('v2.1.0');
    expect(updateCard).toHaveTextContent('Thermal printer reliability fixes');

    // Expand In-App Live Log Viewer and switch tabs
    await user.click(screen.getByRole('button', { name: /In-App Live Log Viewer/i }));
    await waitFor(() => expect(bridge.getLogs).toHaveBeenCalledWith('backend', 120));
    expect(await screen.findByText(/Uvicorn running on 127\.0\.0\.1:18420/)).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'desktop.log' }));
    await waitFor(() => expect(bridge.getLogs).toHaveBeenCalledWith('desktop', 120));
    expect(await screen.findByText(/Electron shell ready/)).toBeInTheDocument();
  }, 15_000);
});
