import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal, resetReceiptDrawerGuard } from '@/modules/pos/components/POSReceiptModal';
import { DesktopBridge } from '@/shared/lib/desktop';
import { SaleRecord } from '@/shared/types';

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
    resetReceiptDrawerGuard();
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

  it('says the drawer did not open when the receipt printed and the kick failed', async () => {
    const bridge = makeBridge({
      printReceiptHtml: vi.fn(async () => ({ ok: true, drawer: { ok: false, error: 'OpenPrinter failed (1801)' } })),
    });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{ pharmacy_name_en: 'PharmaCore' }} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));

    // the paper is done, so no print dialog is opened - but a cash sale with a shut drawer is said out loud
    expect(await screen.findByText(/الدرج ما اتفتحش|drawer did not open/i)).toBeInTheDocument();
    expect(bridge.printSilent).not.toHaveBeenCalled();
  });

  it('words a failed manual drawer kick in Arabic instead of showing the spooler text', async () => {
    const bridge = makeBridge({ openCashDrawer: vi.fn(async () => ({ ok: false, error: 'OpenPrinter failed (1801) for XP-80C' })) });
    window.pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{ pharmacy_name_en: 'PharmaCore' }} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /Open Drawer/i }));

    expect(await screen.findByText(/\u0627\u0644\u062f\u0631\u062c \u0645\u0627 \u0627\u062a\u0641\u062a\u062d\u0634|drawer did not open/i)).toBeInTheDocument();
    expect(screen.queryByText(/OpenPrinter failed/)).not.toBeInTheDocument();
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

  it('does not send a second silent job when the thermal print fails: it opens the print dialog instead', async () => {
    const bridge = makeBridge({ printReceiptHtml: vi.fn(async () => ({ ok: false, error: 'spooler busy' })) });
    window.pharmacoreDesktop = bridge;
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );

    await user.click(screen.getByRole('button', { name: /^Print$/i }));
    await waitFor(() => expect(printSpy).toHaveBeenCalledTimes(1));
    expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1);
    expect(bridge.printSilent).not.toHaveBeenCalled();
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
  it('prints every discount on the bill, not only the one put on the invoice (#2088)', async () => {
    // The server's subtotal is the gross of the lines and discount_amount is the invoice's own discount. Printing
    // that field alone gave 10.00 for a bill whose discounts were 13.60, while the backend PDF for the same invoice
    // printed 13.60 - two copies of one invoice with different numbers.
    const sale: SaleRecord = {
      ...SAMPLE_SALE,
      subtotal: 304,
      discount_amount: 10,
      total_amount: 290.4,
      amount_paid: 290.4,
      change_amount: 0,
      items: [
        { ...SAMPLE_SALE.items[0], quantity: 2, unit_price: 100, discount_amount: 3.6, line_total: 196.4 },
        { ...SAMPLE_SALE.items[0], id: 2, medicine_id: 11, quantity: 1, unit_price: 104, discount_amount: 0, line_total: 104 },
      ],
    };
    // the amount is read in English digits here: the Arabic till formats it as ١٣٫٦٠ and the point is the sum
    localStorage.setItem('pharmacore_lang', 'en');
    render(
      <AppProvider>
        <POSReceiptModal sale={sale} shop={{}} onClose={() => {}} onPrint={() => {}} />
      </AppProvider>
    );
    await waitFor(() => expect(screen.getByTestId('receipt-discount-line')).toHaveTextContent('13.60'));
  });

  it('prints each item row as its gross, so the rows add up to the subtotal (#2098)', async () => {
    // A piastre off one line used to print 196.40 on the row while the subtotal row said 304.00, and the discount row
    // took the 3.60 off again: the customer adding the rows came up short of the slip's own subtotal.
    const sale: SaleRecord = {
      ...SAMPLE_SALE,
      subtotal: 304,
      discount_amount: 10,
      total_amount: 290.4,
      amount_paid: 290.4,
      change_amount: 0,
      items: [
        { ...SAMPLE_SALE.items[0], quantity: 2, unit_price: 100, discount_amount: 3.6, line_total: 196.4 },
        { ...SAMPLE_SALE.items[0], id: 2, medicine_id: 11, quantity: 1, unit_price: 104, discount_amount: 0, line_total: 104 },
      ],
    };
    localStorage.setItem('pharmacore_lang', 'en');
    render(
      <AppProvider>
        <POSReceiptModal sale={sale} shop={{}} onClose={() => {}} onPrint={() => {}} />
      </AppProvider>
    );
    // 200.00 + 104.00 = 304.00, the subtotal row, and the discount row below carries the 3.60 once
    await waitFor(() => expect(document.body.textContent || '').toContain('200.00'));
    expect(document.body.textContent || '').toContain('104.00');
    expect(document.body.textContent || '').not.toContain('196.40');
  });

  it('prints the unit price at the precision that makes the row multiply out (#2458)', async () => {
    // Three boxes at 33.3267 are 99.98. Printed as 33.33 the qty line reads 99.99 beside an amount of 99.98, a piastre
    // the customer can work out at the counter; the backend PDF already prints 33.3267 for this row.
    const sale: SaleRecord = {
      ...SAMPLE_SALE,
      subtotal: 99.98,
      discount_amount: 0,
      total_amount: 113.98,
      amount_paid: 113.98,
      change_amount: 0,
      items: [
        { ...SAMPLE_SALE.items[0], quantity: 3, sold_quantity: 3, sold_unit: 'box', unit: 'box',
          unit_price: 33.33, sold_unit_price: 33.33, discount_amount: 0, line_total: 99.98 },
      ],
    };
    localStorage.setItem('pharmacore_lang', 'en');
    render(
      <AppProvider>
        <POSReceiptModal sale={sale} shop={{}} onClose={() => {}} onPrint={() => {}} />
      </AppProvider>
    );
    await waitFor(() => expect(document.body.textContent || '').toContain('33.3267'));
    // 3 x 33.3267 = 99.9801, which is the 99.98 on the row; 3 x 33.33 would be 99.99
    expect(document.body.textContent || '').toContain('99.98');
  });

  it('keeps two decimals on the unit price when they already multiply out', async () => {
    const sale: SaleRecord = {
      ...SAMPLE_SALE,
      subtotal: 99.99,
      discount_amount: 0,
      total_amount: 113.99,
      amount_paid: 113.99,
      change_amount: 0,
      items: [
        { ...SAMPLE_SALE.items[0], quantity: 3, sold_quantity: 3, sold_unit: 'box', unit: 'box',
          unit_price: 33.33, sold_unit_price: 33.33, discount_amount: 0, line_total: 99.99 },
      ],
    };
    localStorage.setItem('pharmacore_lang', 'en');
    render(
      <AppProvider>
        <POSReceiptModal sale={sale} shop={{}} onClose={() => {}} onPrint={() => {}} />
      </AppProvider>
    );
    await waitFor(() => expect(document.body.textContent || '').toContain('33.33'));
    expect(document.body.textContent || '').not.toContain('33.3267');
  });

  it('prints no discount row when the bill has no discount at all', async () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={SAMPLE_SALE} shop={{}} onClose={() => {}} onPrint={() => {}} />
      </AppProvider>
    );
    expect(screen.queryByTestId('receipt-discount-line')).toBeNull();
  });
  it('prints the tax number the sale carries, not the settings snapshot the till opened with (#2429)', async () => {
    // The owner changes the tax number while a terminal is open. The snapshot the page took at load is older than the
    // sale, and the paper is the ETA document: it prints what the server wrote with the sale.
    render(
      <AppProvider>
        <POSReceiptModal
          sale={{ ...SAMPLE_SALE, shop: { tax_number: '999-888-777', pharmacy_name_en: 'Pharmacy Now' } }}
          shop={{ tax_number: '111-222-333', pharmacy_name_en: 'Pharmacy Then' }}
          onClose={() => {}}
          onPrint={() => {}}
        />
      </AppProvider>
    );
    const text = document.body.textContent || '';
    expect(text).toContain('999-888-777');
    expect(text).not.toContain('111-222-333');
    expect(text).toContain('Pharmacy Now');
    expect(text).not.toContain('Pharmacy Then');
  });
});
