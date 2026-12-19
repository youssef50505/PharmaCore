import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnVoucherModal, ReturnVoucherData } from '@/modules/pos/components/ReturnVoucherModal';
import { DesktopBridge } from '@/shared/lib/desktop';

const RET: ReturnVoucherData = {
  return_number: 'RET-00012',
  invoice_number: 'INV-2026-0042',
  created_at: '2026-12-02T10:00:00Z',
  user_name_en: 'Dr. Omar',
  user_name_ar: 'د. عمر',
  refund_method: 'cash',
  refund_amount: 75,
  debt_part: 0,
  reason: 'expired strips',
  items: [
    { medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', unit: 'strip', quantity: 3, amount: 45 },
    { medicine_name_en: 'Flagyl', medicine_name_ar: 'فلاجيل', unit: 'tablet', quantity: 6, amount: 30 },
  ],
};

function makeBridge(overrides: Partial<DesktopBridge> = {}): DesktopBridge {
  return {
    isDesktop: true,
    platform: 'win32',
    appVersion: '2.0.0',
    getConfig: vi.fn(async () => ({
      mode: 'local', lanServerUrl: '', localPort: 18420, databaseUrl: '', printerName: 'XP-80C',
      silentPrint: true, paperWidthMm: 80, autoOpenCashDrawer: true, updateFeedUrl: '',
    })),
    saveConfig: vi.fn(async (p) => ({ mode: 'local', lanServerUrl: '', localPort: 18420, databaseUrl: '', printerName: 'XP-80C', silentPrint: true, paperWidthMm: 80, autoOpenCashDrawer: true, updateFeedUrl: '', ...p })),
    getStatus: vi.fn(async () => ({ state: 'running', mode: 'local', apiUrl: 'http://127.0.0.1:18420', restarts: 0, version: '2.0.0', isPackaged: true })),
    listPrinters: vi.fn(async () => []),
    printSilent: vi.fn(async () => ({ ok: true })),
    printReceiptHtml: vi.fn(async () => ({ ok: true })),
    printTestReceipt: vi.fn(async () => ({ ok: true })),
    openCashDrawer: vi.fn(async () => ({ ok: true })),
    openPath: vi.fn(async () => ({ ok: true })),
    getLogs: vi.fn(async () => ({ ok: true, content: '', path: '' })),
    listLocalBackups: vi.fn(async () => []),
    exportBackupToDisk: vi.fn(async () => ({ ok: true })),
    checkConnection: vi.fn(async () => ({ ok: true })),
    discoverLanServers: vi.fn(async () => []),
    restartBackend: vi.fn(async () => ({ ok: true })),
    checkForUpdates: vi.fn(async () => ({ checked: true, currentVersion: '2.0.0', updateAvailable: false })),
    onStatusChange: vi.fn(() => () => {}),
    onNavigate: vi.fn(() => () => {}),
    ...overrides,
  };
}

const setup = (ret: ReturnVoucherData | null = RET, onClose = vi.fn()) => {
  render(<AppProvider><ReturnVoucherModal ret={ret} shop={{ pharmacy_name_en: 'PharmaCore' }} onClose={onClose} /></AppProvider>);
  return onClose;
};

describe('ReturnVoucherModal', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete window.pharmacoreDesktop;
  });
  afterEach(() => {
    delete window.pharmacoreDesktop;
    vi.restoreAllMocks();
  });

  it('renders the return number, items with units, refund total, reason and signature lines', () => {
    setup();
    expect(screen.getByText('RET-00012')).toBeInTheDocument();
    expect(screen.getByText('INV-2026-0042')).toBeInTheDocument();
    expect(screen.getByText('Panadol Extra')).toBeInTheDocument();
    expect(screen.getByText('3 strips')).toBeInTheDocument();
    expect(screen.getByText('6 tablets')).toBeInTheDocument();
    expect(screen.getByText(/expired strips/)).toBeInTheDocument();
    expect(screen.getByText(/Customer signature/)).toBeInTheDocument();
    expect(screen.getByText(/Pharmacist/)).toBeInTheDocument();
  });

  it('prints the pharmacy tax number and phone when the settings hold them', () => {
    render(<AppProvider><ReturnVoucherModal ret={RET} shop={{ pharmacy_name_en: 'PharmaCore', tax_number: 'EG-774-552-901', phone: '19011' }} onClose={vi.fn()} /></AppProvider>);
    expect(screen.getByTestId('voucher-shop-tax')).toBeInTheDocument();
    expect(screen.getByText(/EG-774-552-901/)).toBeInTheDocument();
    expect(screen.getByText(/19011/)).toBeInTheDocument();
  });

  it('prints the tax number the return carries, not the settings snapshot the till opened with (#2109)', () => {
    // The owner changes the tax number while a terminal is open. The snapshot the page took at load is newer than
    // the return, and the voucher is a document: it prints what the server wrote with the return.
    render(
      <AppProvider>
        <ReturnVoucherModal
          ret={{ ...RET, shop: { tax_number: '999-888-777', pharmacy_name_en: 'Pharmacy Now' } }}
          shop={{ tax_number: '111-222-333', pharmacy_name_en: 'Pharmacy Then' }}
          onClose={vi.fn()}
        />
      </AppProvider>
    );
    const text = document.body.textContent || '';
    expect(text).toContain('999-888-777');
    expect(text).not.toContain('111-222-333');
    expect(text).toContain('Pharmacy Now');
    expect(text).not.toContain('Pharmacy Then');
  });

  it('prints no empty tax line when the settings hold no number', () => {
    setup();
    expect(screen.queryByTestId('voucher-shop-tax')).not.toBeInTheDocument();
    expect(screen.queryByText(/Tax No\./)).not.toBeInTheDocument();
  });

  it('shows the debt-cancelled share when part of the refund cancels debt', () => {
    setup({ ...RET, refund_method: 'credit', debt_part: 50 });
    expect(screen.getByText(/Of it debt cancelled/)).toBeInTheDocument();
  });

  it('an insured return shows the insurer share and the net cash to the customer', () => {
    setup({ ...RET, refund_amount: 100, company_part: 30, debt_part: 20 });
    expect(screen.getByText(/Insurer share/)).toBeInTheDocument();
    expect(screen.getByText(/Of it debt cancelled/)).toBeInTheDocument();
    expect(screen.getByText(/Net to customer/)).toBeInTheDocument(); // 100 - 30 - 20 = 50
  });

  it('renders Arabic labels when the UI language is Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    expect(screen.getByText('إيصال مرتجع')).toBeInTheDocument();
    expect(screen.getByText(/توقيع العميل/)).toBeInTheDocument();
    expect(screen.getByText('بنادول إكسترا')).toBeInTheDocument();
  });

  it('Escape closes the voucher, like the return-entry modal', () => {
    const onClose = vi.fn();
    render(
      <AppProvider>
        <ReturnVoucherModal ret={RET} shop={{}} onClose={onClose} />
      </AppProvider>
    );
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('silent-prints thermally at 58mm and opens the drawer for a cash refund', async () => {
    const bridge = makeBridge({ getConfig: vi.fn(async () => ({ mode: 'local', lanServerUrl: '', localPort: 18420, databaseUrl: '', printerName: 'XP-58', silentPrint: true, paperWidthMm: 58, autoOpenCashDrawer: true, updateFeedUrl: '' })) });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    setup();
    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [htmlArg, optsArg] = (bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(htmlArg).toContain('RET-00012');
    expect(htmlArg).toContain('width: 54mm;');
    expect(optsArg).toEqual({ deviceName: 'XP-58', copies: 1, paperWidthMm: 58, openDrawer: true });
  });

  it('keeps the drawer shut for a non-cash refund', async () => {
    const bridge = makeBridge();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    setup({ ...RET, refund_method: 'wallet' });
    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [, optsArg] = (bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(optsArg.openDrawer).toBe(false);
  });

  it('a split-tender return lists what went back on each rail, and opens the drawer for the cash leg', async () => {
    const bridge = makeBridge();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    setup({ ...RET, refund_method: 'card', refund_amount: 46, rails: { cash: 20, card: 26 } });
    expect(screen.getByTestId('rail-cash')).toHaveTextContent('Cash');
    expect(screen.getByTestId('rail-cash')).toHaveTextContent('20');
    expect(screen.getByTestId('rail-card')).toHaveTextContent('Card');
    expect(screen.getByTestId('rail-card')).toHaveTextContent('26');
    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    expect((bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0][1].openDrawer).toBe(true);
  });

  it('renders nothing when there is no return to show', () => {
    const { container } = render(<AppProvider><ReturnVoucherModal ret={null} shop={{}} onClose={() => {}} /></AppProvider>);
    expect(container.querySelector('[role="dialog"]')).toBeNull();
  });
});
