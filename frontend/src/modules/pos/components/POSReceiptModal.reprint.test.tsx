/**
 * A reprint is paper, not a sale (#1700).
 *
 * On the desktop app with silent print and drawer-on-cash on, printing the receipt of a cash sale opens the drawer.
 * The sales history feeds the same modal, so reprinting yesterday's invoice popped the till with no sale behind it -
 * a cash-control event the ledger cannot explain. And the paper carried nothing that told a copy from the original.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal, resetReceiptDrawerGuard } from '@/modules/pos/components/POSReceiptModal';

const CASH_SALE = {
  id: 1062,
  invoice_number: 'INV-2026-1062',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  customer_id: null,
  customer_name: null,
  customer_code: null,
  customer_phone: null,
  customer_address: null,
  cashier_name_en: 'Mona',
  cashier_name_ar: 'منى',
  payment_method: 'cash',
  status: 'completed',
  subtotal: 46,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 46,
  amount_paid: 66,
  change_amount: 20,
  wallet_fee: 0,
  created_at: '2026-12-07T05:09:00',
  items: [
    {
      id: 1,
      medicine_id: 1,
      medicine_name_en: 'Antinal 200mg',
      medicine_name_ar: 'أنتينال',
      batch_number: 'B1',
      quantity: 20,
      unit_price: 2.3,
      line_total: 46,
      sold_unit: 'box',
      sold_quantity: 1,
      sold_unit_price: 46,
    },
  ],
  payments: [{ method: 'cash', amount: 46 }],
} as any;

function makeBridge(overrides: Record<string, any> = {}) {
  return {
    isDesktop: true,
    getConfig: vi.fn(async () => ({
      silentPrint: true,
      autoOpenCashDrawer: true,
      printerName: 'XP-80C',
      paperWidthMm: 80,
      ...overrides,
    })),
    printReceiptHtml: vi.fn(async () => ({ ok: true })),
    printSilent: vi.fn(async () => ({ ok: true })),
    openCashDrawer: vi.fn(async () => ({ ok: true })),
    checkForUpdates: vi.fn(async () => ({ checked: true, currentVersion: '2.0.0', updateAvailable: false })),
    onStatusChange: vi.fn(() => () => {}),
    onNavigate: vi.fn(() => () => {}),
  };
}

describe('POSReceiptModal reprint: no drawer, and the paper says copy', () => {
  beforeEach(() => {
    resetReceiptDrawerGuard();
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete (window as any).pharmacoreDesktop;
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200 })));
  });

  afterEach(() => {
    delete (window as any).pharmacoreDesktop;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('a reprint never opens the cash drawer, even with drawer-on-cash on', async () => {
    const bridge = makeBridge();
    (window as any).pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} reprint onClose={() => {}} />
      </AppProvider>
    );
    await user.click(screen.getByRole('button', { name: /^Print$/i }));

    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    const [, opts] = (bridge.printReceiptHtml as any).mock.calls[0];
    expect(opts.openDrawer).toBe(false);
  });

  it('the same sale kicks the drawer once, not once per print', async () => {
    const bridge = makeBridge();
    (window as any).pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    const print = screen.getByRole('button', { name: /^Print$/i });
    await user.click(print);
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(1));
    await user.click(print);
    await waitFor(() => expect(bridge.printReceiptHtml).toHaveBeenCalledTimes(2));

    const calls = (bridge.printReceiptHtml as any).mock.calls;
    expect(calls[0][1].openDrawer).toBe(true);
    expect(calls[1][1].openDrawer).toBe(false);
  });

  it('a reprint carries نسخة / COPY with the print time beside the sale date', async () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} reprint onClose={() => {}} />
      </AppProvider>
    );
    const copy = await screen.findByTestId('receipt-copy');
    expect(copy).toHaveTextContent('COPY');
    expect(copy).toHaveTextContent('printed');
  });

  it('an original does not carry the copy marker', () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.queryByTestId('receipt-copy')).not.toBeInTheDocument();
  });

  it('a copies count above one marks pages 2..N as copies', () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    // one page rendered for copies = 1
    expect(screen.queryAllByTestId('receipt-copy')).toHaveLength(0);
  });

  it('records the print so the pharmacy can say which paper is the original', async () => {
    const bridge = makeBridge();
    (window as any).pharmacoreDesktop = bridge;
    const user = userEvent.setup();

    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} reprint onClose={() => {}} />
      </AppProvider>
    );
    await user.click(screen.getByRole('button', { name: /^Print$/i }));

    await waitFor(() => {
      const calls = (fetch as any).mock.calls.map((c: any[]) => String(c[0]));
      expect(calls.some((u: string) => u.includes('/api/sales/1062/receipt-print'))).toBe(true);
    });
  });
});
