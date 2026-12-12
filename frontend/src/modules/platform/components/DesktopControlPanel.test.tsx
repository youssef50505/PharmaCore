import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
      return { ok: true, config: { ...currentCfg } };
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
    getPrinterCalibration: vi.fn(async () => ({
      paperWidthMm: 80 as const,
      margins: { leftMm: 0, rightMm: 0, topMm: 0, bottomMm: 0 },
      horizontalOffsetDots: 0,
      arabicCodePage: 31,
      rawMode: false,
    })),
    savePrinterCalibration: vi.fn(async (partial) => ({
      paperWidthMm: 80 as const,
      margins: { leftMm: 0, rightMm: 0, topMm: 0, bottomMm: 0, ...(partial.margins || {}) },
      horizontalOffsetDots: partial.horizontalOffsetDots ?? 0,
      arabicCodePage: partial.arabicCodePage ?? 31,
      rawMode: partial.rawMode ?? false,
      updatedAt: '2026-11-27T10:00:00.000Z',
    })),
    printCalibrationSlip: vi.fn(async () => ({ ok: true })),
    setScannerCapture: vi.fn(async () => ({ ok: true })),
    diagnoseScanner: vi.fn(async () => ({
      keystrokes: 30,
      durationMs: 120,
      averageGapMs: 4,
      maxGapMs: 9,
      charsPerSecond: 241,
      looksLikeScanner: true,
      verdict: 'Scanner detected: 30 keystrokes at ~241 chars/s, GS1 payload parsed.',
      raw: '01062210340300141727033110B1',
      scan: {
        isGs1: true,
        gtin: '06221034030014',
        ean13: '6221034030014',
        expiryDate: '2027-03-31',
        batchNumber: 'B1',
        serialNumber: '',
        isExpired: false,
        checkDigitValid: true,
        warnings: [],
      },
    })),
    onScannerScan: vi.fn(() => () => {}),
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

  it('says so when the machine has no printer, instead of showing a normal-looking empty list', async () => {
    const bridge = createDesktopMock({ listPrinters: vi.fn(async () => []) });
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await waitFor(() => expect(bridge.listPrinters).toHaveBeenCalled());
    expect(await screen.findByTestId('no-printers')).toHaveTextContent(/No printer found|مفيش طابعة/);
    // the system default is still selectable, so the till can keep printing
    expect(screen.getByRole('option', { name: /System Default Printer|الطابعة الافتراضية/ })).toBeInTheDocument();
  });

  it('says the printer list could not be read when the first read fails', async () => {
    const bridge = createDesktopMock({ listPrinters: vi.fn(async () => { throw new Error('spooler not running'); }) });
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    expect(await screen.findByTestId('no-printers')).toHaveTextContent(/could not be read|مقدرناش نقرا/);
  });

  it('shows the offline line when the update check cannot reach the internet', async () => {
    const bridge = createDesktopMock({
      checkUpdate: vi.fn(async () => ({
        state: 'error' as const,
        currentVersion: '2.0.0',
        errorCode: 'offline' as const,
        error: 'net::ERR_INTERNET_DISCONNECTED',
      })),
    });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await user.click(await screen.findByRole('button', { name: /Check for Updates/i }));
    const card = await screen.findByTestId('desktop-update-result');
    expect(within(card).getByText(/No internet connection/i)).toBeInTheDocument();
    expect(within(card).getByText('net::ERR_INTERNET_DISCONNECTED')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: /Try again/i })).toBeInTheDocument();
  });

  it('says the desktop app is on the latest version when the check finds no update', async () => {
    const bridge = createDesktopMock({
      checkUpdate: vi.fn(async () => ({ state: 'none' as const, currentVersion: '2.0.0' })),
    });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await user.click(await screen.findByRole('button', { name: /Check for Updates/i }));
    expect(await screen.findByText(/You are on the latest version \(v2\.0\.0\)/i)).toBeInTheDocument();
  });

  it('recovers when the update check itself throws, instead of leaving the button spinning', async () => {
    const bridge = createDesktopMock({
      checkUpdate: vi.fn(async () => { throw new Error('release feed unavailable'); }),
    });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    const button = await screen.findByRole('button', { name: /Check for Updates/i });
    await user.click(button);
    await waitFor(() => expect(screen.getByRole('button', { name: /Check for Updates/i })).not.toBeDisabled());
    expect(screen.queryByTestId('desktop-update-result')).not.toBeInTheDocument();
  });

  it('offers the release page instead of an in-app download on an older build', async () => {
    const bridge = createDesktopMock({ checkUpdate: undefined, downloadUpdate: undefined });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await user.click(await screen.findByRole('button', { name: /Check for Updates/i }));
    expect(await screen.findByRole('link', { name: /Open Release Page/i })).toHaveAttribute(
      'href',
      'https://releases.pharmacore.local/v2.1.0',
    );
    expect(screen.queryByRole('button', { name: /Download update/i })).not.toBeInTheDocument();
  });

  it('keeps a saved printer visible as "not found" when it is missing from the machine, instead of showing System Default', async () => {
    const bridge = createDesktopMock({
      listPrinters: vi.fn(async () => [{ name: 'EPSON-TM', displayName: 'Epson TM-T20III', isDefault: true, status: 0 }]),
    });
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    const picker = (await screen.findByLabelText(/Thermal Receipt Printer/i)) as HTMLSelectElement;
    await waitFor(() => expect(screen.getByRole('option', { name: /Epson TM-T20III/ })).toBeInTheDocument());
    // the saved config still points at XP-80C, which this machine no longer has
    expect(picker.value).toBe('XP-80C');
    expect(within(picker).getByRole('option', { name: /XP-80C.*not found/i })).toBeInTheDocument();
    expect(screen.getByTestId('printer-missing')).toHaveTextContent(/not on this machine|مش موجودة/);
  });

  it('words a refused save in Arabic from the code, and keeps the main process text out of the toast', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const bridge = createDesktopMock();
    bridge.saveConfig = vi.fn(async () => ({
      ok: false,
      code: 'path_not_absolute',
      params: { what: 'backup folder' },
      message: 'backup folder must be a full path',
    })) as unknown as typeof bridge.saveConfig;
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await screen.findByDisplayValue('18420');
    fireEvent.click(screen.getByRole('button', { name: /حفظ إعدادات الديسكتوب/ }));
    expect(await screen.findByText(/المسار لازم يكون مسار كامل/)).toBeInTheDocument();
    expect(screen.queryByText(/must be a full path/)).toBeNull();
  });

  it('says the engine restarted when the save needed one, so a paused till is not a surprise', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const bridge = createDesktopMock();
    bridge.saveConfig = vi.fn(async (partial) => ({
      ok: true,
      config: {
        mode: 'local',
        lanServerUrl: '',
        localPort: 18420,
        databaseUrl: '',
        printerName: 'XP-80C',
        silentPrint: true,
        paperWidthMm: 80,
        autoOpenCashDrawer: true,
        updateFeedUrl: '',
        ...partial,
      },
      restarted: true,
    })) as unknown as typeof bridge.saveConfig;
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await screen.findByDisplayValue('18420');
    fireEvent.click(screen.getByRole('button', { name: /حفظ إعدادات الديسكتوب/ }));
    expect(await screen.findByText(/المحرك اتعاد تشغيله/)).toBeInTheDocument();
    expect(screen.queryByText(/تم حفظ إعدادات تطبيق الديسكتوب بنجاح/)).toBeNull();
  });

  it('keeps the plain saved toast when the save did not restart the engine', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const bridge = createDesktopMock();
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await screen.findByDisplayValue('18420');
    fireEvent.click(screen.getByRole('button', { name: /حفظ إعدادات الديسكتوب/ }));
    expect(await screen.findByText(/تم حفظ إعدادات تطبيق الديسكتوب بنجاح/)).toBeInTheDocument();
    expect(screen.queryByText(/المحرك اتعاد تشغيله/)).toBeNull();
  });

  it('accepts Arabic-Indic digits in the engine port field', async () => {
    const bridge = createDesktopMock();
    window.pharmacoreDesktop = bridge;
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    const port = await screen.findByDisplayValue('18420');
    fireEvent.change(port, { target: { value: '١٨٤٢١' } });
    expect(screen.getByDisplayValue('18421')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Save Desktop Settings|حفظ إعدادات الديسكتوب/ }));
    await waitFor(() => expect(bridge.saveConfig).toHaveBeenCalled());
    expect((bridge.saveConfig as ReturnType<typeof vi.fn>).mock.calls[0][0].localPort).toBe(18421);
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

describe('DesktopControlPanel printer calibration and scanner diagnostics', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete window.pharmacoreDesktop;
  });

  afterEach(() => {
    delete window.pharmacoreDesktop;
    vi.restoreAllMocks();
  });

  it('clamps a horizontal offset past what the printer can take, and says so', async () => {
    const mock = createDesktopMock();
    window.pharmacoreDesktop = mock;
    const user = userEvent.setup();
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );
    await waitFor(() => expect(mock.getPrinterCalibration).toHaveBeenCalled());
    const offset = await screen.findByLabelText('Horizontal offset (dots)');
    await user.clear(offset);
    await user.type(offset, '999');
    expect((offset as HTMLInputElement).value).toBe('64');
    expect(screen.getByTestId('offset-clamped')).toHaveTextContent(/64/);
    await user.click(screen.getByRole('button', { name: /Save calibration/i }));
    await waitFor(() => expect(mock.savePrinterCalibration).toHaveBeenCalled());
    expect(vi.mocked(mock.savePrinterCalibration).mock.calls[0][0].horizontalOffsetDots).toBe(64);
  });

  it('saves measured gutters, prints the calibration slip, and renders a captured GS1 scan', async () => {
    const mock = createDesktopMock();
    let scanCallback: ((payload: unknown) => void) | null = null;
    mock.onScannerScan = vi.fn((cb: (payload: unknown) => void) => {
      scanCallback = cb;
      return () => {};
    }) as unknown as DesktopBridge['onScannerScan'];
    window.pharmacoreDesktop = mock;

    const user = userEvent.setup();
    render(
      <AppProvider>
        <DesktopControlPanel />
      </AppProvider>
    );

    await waitFor(() => expect(mock.getPrinterCalibration).toHaveBeenCalled());

    const left = await screen.findByLabelText('Left margin (mm)');
    await user.clear(left);
    await user.type(left, '3');
    await user.click(screen.getByRole('button', { name: /Save calibration/i }));

    await waitFor(() => expect(mock.savePrinterCalibration).toHaveBeenCalled());
    expect(vi.mocked(mock.savePrinterCalibration).mock.calls[0][0].margins?.leftMm).toBe(3);

    await user.click(screen.getByRole('button', { name: /Print calibration slip/i }));
    await waitFor(() =>
      expect(mock.printCalibrationSlip).toHaveBeenCalledWith({ deviceName: 'XP-80C', paperWidthMm: 80 })
    );

    // no capture switch on the screen: with capture on the shell swallows every keystroke, so the keyboard dies
    expect(screen.queryByRole('button', { name: /scanner capture/i })).not.toBeInTheDocument();
    expect(mock.setScannerCapture).not.toHaveBeenCalled();

    await act(async () => {
      scanCallback?.({
        raw: '01062210340300141727033110B1',
        durationMs: 120,
        keystrokes: 30,
        samples: [{ key: '0', at: 1000 }],
        scan: {
          isGs1: true,
          gtin: '06221034030014',
          ean13: '6221034030014',
          expiryDate: '2027-03-31',
          batchNumber: 'B1',
          serialNumber: '',
          isExpired: false,
          checkDigitValid: true,
          warnings: [],
        },
      });
    });

    const reading = await screen.findByTestId('scanner-reading');
    expect(reading).toHaveTextContent('06221034030014');
    expect(reading).toHaveTextContent('2027-03-31');
    expect(reading).toHaveTextContent('B1');
    expect(reading).toHaveTextContent('GS1 payload parsed');
  });
});
