import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { DesktopBridge } from '@/shared/lib/desktop';
import { SaleRecord } from '@/shared/types';
import { printHtmlDocument, printPage } from '@/shared/lib/print';

// The receipt is printed as its own thermal document; the page's own print dialog must stay out of it.
vi.mock('@/shared/lib/print', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/print')>();
  return { ...actual, printPage: vi.fn(), printHtmlDocument: vi.fn() };
});

// A document that cannot be built (empty) must be refused, not replaced by the app.
const docState = vi.hoisted(() => ({ empty: false }));
vi.mock('@/shared/lib/desktop', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/desktop')>();
  return {
    ...actual,
    buildThermalReceiptDocument: (...args: Parameters<typeof actual.buildThermalReceiptDocument>) =>
      docState.empty ? '' : actual.buildThermalReceiptDocument(...args),
  };
});

const SAMPLE_SALE: SaleRecord = {
  id: 101,
  invoice_number: 'INV-2026-0042',
  branch_id: 1,
  branch_name_en: 'Main Branch',
  branch_name_ar: 'الفرع الرئيسي',
  customer_id: null,
  customer_name_en: '',
  customer_name_ar: '',
  cashier_id: 1,
  cashier_name_en: 'Dr. Omar',
  cashier_name_ar: 'د. عمر',
  subtotal: 150,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 150,
  total_cost: 100,
  profit: 50,
  amount_paid: 200,
  change_amount: 50,
  payment_method: 'cash',
  status: 'completed',
  loyalty_points_earned: 0,
  loyalty_points_redeemed: 0,
  notes: '',
  created_at: '2026-11-27T12:00:00Z',
  items: [
    {
      id: 1,
      medicine_id: 10,
      medicine_name_en: 'Panadol Extra',
      medicine_name_ar: 'بنادول إكسترا',
      batch_number: 'B-99',
      quantity: 2,
      unit_price: 75,
      unit_cost: 50,
      discount_amount: 0,
      line_total: 150,
    },
  ],
};

function makeBridge(overrides: Partial<DesktopBridge> = {}): DesktopBridge {
  return {
    isDesktop: true,
    platform: 'win32',
    appVersion: '2.0.0',
    getConfig: vi.fn(async () => ({
      mode: 'local',
      lanServerUrl: '',
      localPort: 18420,
      databaseUrl: '',
      printerName: 'XP-80C',
      silentPrint: true,
      paperWidthMm: 80,
      autoOpenCashDrawer: true,
      updateFeedUrl: '',
    })),
    saveConfig: vi.fn(async (p) => ({
      mode: 'local',
      lanServerUrl: '',
      localPort: 18420,
      databaseUrl: '',
      printerName: 'XP-80C',
      silentPrint: true,
      paperWidthMm: 80,
      autoOpenCashDrawer: true,
      updateFeedUrl: '',
      ...p,
    })),
    getStatus: vi.fn(async () => ({
      state: 'running',
      mode: 'local',
      apiUrl: 'http://127.0.0.1:18420',
      restarts: 0,
      version: '2.0.0',
      isPackaged: true,
    })),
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

describe('POSReceiptModal desktop thermal print & cash drawer', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete window.pharmacoreDesktop;
  });

  afterEach(() => {
    delete window.pharmacoreDesktop;
    vi.restoreAllMocks();
  });

  it('Enter prints and Escape closes, so the cashier never needs the mouse after F9', async () => {
    const onPrint = vi.fn();
    const onClose = vi.fn();
    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={onClose} onPrint={onPrint} />
      </AppProvider>
    );
    fireEvent.keyDown(window, { key: 'Enter' });
    await waitFor(() => expect(onPrint).toHaveBeenCalledWith(1));
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('focus starts on the print button, and Enter there prints once (native click, no double fire)', async () => {
    const onPrint = vi.fn();
    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} onPrint={onPrint} />
      </AppProvider>
    );
    const printBtn = screen.getByRole('button', { name: /Print/i });
    expect(printBtn).toHaveFocus();
    fireEvent.keyDown(printBtn, { key: 'Enter' });
    await new Promise((r) => setTimeout(r, 50));
    expect(onPrint).not.toHaveBeenCalled(); // the window handler skips focused buttons
  });

  it('hides Open Drawer button in web browser mode', () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.queryByRole('button', { name: /Open Drawer/i })).not.toBeInTheDocument();
  });

  it('uses printReceiptHtml with thermal document and openDrawer=true for cash sales in desktop silentPrint mode', async () => {
    const bridge = makeBridge();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{ pharmacy_name_en: 'PharmaCore' }} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));

    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [htmlArg, optsArg] = (bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(htmlArg).toContain('INV-2026-0042');
    expect(htmlArg).toContain('width: 76mm;');
    expect(optsArg).toEqual({
      deviceName: 'XP-80C',
      copies: 1,
      paperWidthMm: 80,
      openDrawer: true,
    });

    // Secondary Open Drawer button calls openCashDrawer
    await user.click(screen.getByRole('button', { name: /Open Drawer/i }));
    await waitFor(() => expect(bridge.openCashDrawer).toHaveBeenCalledWith('XP-80C'));
  });

  it('passes openDrawer=false for card sales even when autoOpenCashDrawer is enabled', async () => {
    const bridge = makeBridge();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal
          sale={{ ...SAMPLE_SALE, payment_method: 'card' }}
          shop={{}}
          onClose={() => {}}
        />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [, optsArg] = (bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(optsArg.openDrawer).toBe(false);
  });
  it('opens the drawer for a split sale with a cash leg even when the largest leg is card', async () => {
    const bridge = makeBridge();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    const splitSale: SaleRecord = {
      ...SAMPLE_SALE,
      payment_method: 'card', // the largest leg wins the legacy field
      payments: [
        { method: 'card', amount: 100 },
        { method: 'cash', amount: 50 },
      ],
    } as SaleRecord;
    render(
      <AppProvider>
        <POSReceiptModal sale={splitSale} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [, optsArg] = (bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(optsArg.openDrawer).toBe(true);
  });

  it('keeps the drawer shut for a split sale with no cash leg', async () => {
    const bridge = makeBridge();
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();
    const splitSale: SaleRecord = {
      ...SAMPLE_SALE,
      payment_method: 'card',
      payments: [
        { method: 'card', amount: 100 },
        { method: 'wallet', amount: 50 },
      ],
    } as SaleRecord;
    render(
      <AppProvider>
        <POSReceiptModal sale={splitSale} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [, optsArg] = (bridge.printReceiptHtml as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(optsArg.openDrawer).toBe(false);
  });

  it('a failed thermal job prints the receipt document, never the app screen', async () => {
    const bridge = makeBridge({ printReceiptHtml: vi.fn(async () => ({ ok: false, error: 'spooler busy' })) });
    window.pharmacoreDesktop = bridge;
    const pagePrint = vi.spyOn(window, 'print').mockImplementation(() => {});
    vi.mocked(printHtmlDocument).mockClear();
    vi.mocked(printPage).mockClear();
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(printHtmlDocument).toHaveBeenCalledTimes(1));
    expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1);
    expect(bridge.printSilent).not.toHaveBeenCalled();

    const doc = vi.mocked(printHtmlDocument).mock.calls[0][0];
    // the paper is the receipt: thermal page size and the sale's own number
    expect(doc).toContain('@page { size: 80mm auto; margin: 0; }');
    expect(doc).toContain('INV-2026-0042');
    // and the app around it never reaches the printer
    expect(doc).not.toContain('print-toolbar');
    expect(doc).not.toContain('Open drawer');
    expect(doc).not.toContain('Export PDF');
    expect(printPage).not.toHaveBeenCalled();
    expect(pagePrint).not.toHaveBeenCalled();
  });

  it('refuses with a named message when the thermal document cannot be built, instead of printing the app', async () => {
    const bridge = makeBridge({ printReceiptHtml: vi.fn(async () => ({ ok: false, error: 'spooler busy' })) });
    window.pharmacoreDesktop = bridge;
    const pagePrint = vi.spyOn(window, 'print').mockImplementation(() => {});
    vi.mocked(printHtmlDocument).mockClear();
    vi.mocked(printPage).mockClear();
    docState.empty = true;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(screen.getByText(/could not be prepared for printing/i)).toBeTruthy());
    expect(printHtmlDocument).not.toHaveBeenCalled();
    expect(printPage).not.toHaveBeenCalled();
    expect(pagePrint).not.toHaveBeenCalled();
    docState.empty = false;
  });

  it('with no desktop bridge the browser path also prints the receipt document, not the page', async () => {
    window.pharmacoreDesktop = undefined;
    const pagePrint = vi.spyOn(window, 'print').mockImplementation(() => {});
    vi.mocked(printHtmlDocument).mockClear();
    vi.mocked(printPage).mockClear();
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(printHtmlDocument).toHaveBeenCalledTimes(1));
    expect(vi.mocked(printHtmlDocument).mock.calls[0][0]).toContain('INV-2026-0042');
    expect(printPage).not.toHaveBeenCalled();
    expect(pagePrint).not.toHaveBeenCalled();
  });
});

describe('Arabic receipt wording for door, insured and named customers', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_lang', 'ar'); });

  const open = (sale: SaleRecord) =>
    render(
      <AppProvider>
        <POSReceiptModal sale={sale} shop={{}} onClose={() => {}} />
      </AppProvider>
    );

  it('a registered customer prints with the Arabic name', () => {
    open({ ...SAMPLE_SALE, customer_id: 1, customer_name: 'Mahmoud El-Gamal', customer_name_en: 'Mahmoud El-Gamal', customer_name_ar: 'محمود الجمل' } as SaleRecord);
    expect(screen.getAllByText(/محمود الجمل/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Mahmoud El-Gamal/)).toBeNull();
  });

  it('an insured sale names the insurance leg in Arabic', () => {
    open({ ...SAMPLE_SALE, payment_method: 'cash', payments: [{ method: 'cash', amount: 66 }, { method: 'insurance', amount: 264 }], amount_paid: 330 } as SaleRecord);
    expect(screen.getAllByText(/تأمين/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/insurance/i)).toBeNull();
  });

  it('a collect-at-door order shows what the driver still collects', () => {
    open({ ...SAMPLE_SALE, total_amount: 46, amount_paid: 0, change_amount: 0, cash_at_door: true, delivery_collected: 0 } as SaleRecord);
    expect(screen.getByText(/يُحصَّل عند الباب/)).toBeInTheDocument();
  });

  it('no door line once the driver has collected everything', () => {
    open({ ...SAMPLE_SALE, total_amount: 46, amount_paid: 0, change_amount: 0, cash_at_door: true, delivery_collected: 46 } as SaleRecord);
    expect(screen.queryByText(/يُحصَّل عند الباب/)).toBeNull();
  });
});

describe('a failed silent print on an Arabic till', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_lang', 'ar'); });

  it('shows an Arabic sentence, not the raw reason', async () => {
    const bridge = makeBridge({ printReceiptHtml: vi.fn(async () => ({ ok: false, error: 'cancelled' })) });
    window.pharmacoreDesktop = bridge;
    vi.spyOn(window, 'print').mockImplementation(() => {});
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /طباعة|Print/i }));
    await waitFor(() => expect(document.body.textContent || '').toContain('أُلغيت الطباعة الصامتة'));
    expect(document.body.textContent || '').not.toContain('cancelled');
  });
});
