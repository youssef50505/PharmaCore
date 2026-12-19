import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

/**
 * The item list arrives over the network. A cashier who scans before it lands must not be told the barcode is
 * unregistered - that is the same message a wrong barcode gets, and it sends the cashier looking for the fault in
 * the wrong place. The screen says it is loading, and the scan is held until the list is there.
 */
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Ibuprofen', name_ar: 'Ibuprofen', brand_name: '', active_ingredient: '', barcode: '111', category: 'x',
  manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30,
  margin_percent: 30, min_stock: 0, storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10,
  available_tablets: 200, requires_prescription: false, is_active: true, available_quantity: 10, expired_quantity: 0,
  is_low_stock: false, nearest_expiry: '2028-01-01', nearest_batch_number: 'B1', days_to_expiry: 400,
  is_near_expiry: false, batches: [],
} as unknown as MedicineItem;

/** A barcode arriving from the scanner before the screen has any items. */
const Scan = ({ code }: { code: string }) => {
  const { setPosQuickBarcode } = useApp() as any;
  React.useEffect(() => { setPosQuickBarcode(code); }, [code]);
  return null;
};

function server(hold: { on: boolean; customers?: boolean }) {
  let release: (() => void) | null = null;
  const pendingCustomers: Array<() => void> = [];
  let medicineCalls = 0;
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines')) {
      medicineCalls += 1;
      if (hold.on) return new Promise((res) => { release = () => res(json(200, [MED])); });
      return Promise.resolve(json(200, [MED]));
    }
    if (url.includes('/api/customers')) {
      // held back on purpose: selling must not wait for the customer list
      if (hold.customers) return new Promise((res) => { pendingCustomers.push(() => res(json(200, []))); });
      return Promise.resolve(json(200, []));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    return Promise.resolve(json(200, []));
  }));
  return { release: () => release?.(), releaseCustomers: () => pendingCustomers.forEach((f) => f()), calls: () => medicineCalls };
}

describe('the till before the item list has arrived', () => {
  beforeEach(() => { vi.unstubAllGlobals(); });

  it('says it is loading instead of looking like an empty shop', async () => {
    const s = server({ on: true });
    render(<AppProvider><POSPage /></AppProvider>);
    expect(await screen.findByTestId('pos-catalogue-loading')).toBeInTheDocument();
    s.release();
    await waitFor(() => expect(screen.queryByTestId('pos-catalogue-loading')).not.toBeInTheDocument());
  });

  it('holds a scan made before the list arrived, then puts the item in the cart', async () => {
    const s = server({ on: true });
    render(<AppProvider><POSPage /><Scan code="111" /></AppProvider>);
    await screen.findByTestId('pos-catalogue-loading');
    // the scan happened with no items loaded: nothing may claim the barcode is unregistered
    expect(screen.queryByText(/Barcode not registered/i)).not.toBeInTheDocument();
    s.release();
    await waitFor(() => expect(screen.getByText('Ibuprofen')).toBeInTheDocument());
    expect(screen.queryByText(/Barcode not registered/i)).not.toBeInTheDocument();
  });

  it('is sellable as soon as the item list lands, without waiting for the customer list', async () => {
    // One slow read must not hold the register: a walk-in customer needs the item list and nothing else.
    const s = server({ on: false, customers: true });
    render(<AppProvider><POSPage /><Scan code="111" /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Ibuprofen')).toBeInTheDocument());
    expect(screen.queryByTestId('pos-catalogue-loading')).not.toBeInTheDocument();
    // and the screen says the rest is still coming rather than looking finished
    expect(screen.getByTestId('pos-background-loading')).toBeInTheDocument();
    s.releaseCustomers();
    await waitFor(() => expect(screen.queryByTestId('pos-background-loading')).not.toBeInTheDocument());
  });
});
