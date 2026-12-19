/**
 * A purchase order shows every lot that came in on each line (#1784).
 *
 * The line keeps one batch number and one expiry, so a supplier delivering in two lots left the order naming only
 * the second one. The receipts are read from the ledger and listed under the line, with the quantities adding up to
 * what the line received - and when they do not add up, the screen says so instead of hiding it.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', contact_person: '', phone: '', address: '', payment_terms: 'Net 30', balance_due: 0, is_active: true };

const lot = (batch_number: string, boxes: number, expiry: string) => ({
  medicine_id: 12, batch_number, expiry_date: expiry, boxes, loose_units: 0, units_per_box: 20,
  quantity_tablets: boxes * 20, received_at: '2026-12-05T09:00:00', received_by_en: 'Owner', received_by_ar: 'المدير',
});

const ORDER = (lots: any[], received: number) => ({
  id: 41, po_number: 'PO-2026-0107', supplier_id: 7, supplier_name_en: 'PharmaOverseas', supplier_name_ar: 'فارما أوفرسيز',
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', status: 'received', approval_status: 'approved',
  total_amount: 300, paid_amount: 0, tax_amount: 0, order_date: '2026-12-01', expected_date: null, received_date: '2026-12-05', notes: '',
  receipt_lots: lots,
  items: [
    { id: 91, medicine_id: 11, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity_ordered: 10, unit: 'box',
      quantity_received: 10, quantity_remaining: 0, unit_cost: 30, line_total: 300, batch_number: 'QC-A', expiry_date: '2028-12-31', receipt_lots: [lot('QC-A', 10, '2028-12-31')] },
    { id: 92, medicine_id: 12, medicine_name_en: 'Antinal', medicine_name_ar: 'أنتينال', quantity_ordered: 6, unit: 'box',
      quantity_received: received, quantity_remaining: 0, unit_cost: 20, line_total: 120, batch_number: 'QC-B2', expiry_date: '2029-03-31', receipt_lots: lots },
  ],
});

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

async function openOrders(orders: any[]) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'en');
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
    if (url.includes('/payables-aging')) return Promise.resolve(j(200, { suppliers: [] }));
    if (url.includes('/api/purchases')) return Promise.resolve(j(200, orders));
    if (url.includes('/api/suppliers')) return Promise.resolve(j(200, [SUPPLIER]));
    return Promise.resolve(j(200, []));
  }));
  const user = userEvent.setup();
  render(<AppProvider><SuppliersPage /></AppProvider>);
  await user.click(await screen.findByRole('button', { name: /Purchase Orders|أوامر الشراء/ }));
  await screen.findByText('PO-2026-0107');
}

describe('the purchase order lists the lots it received', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('names both lots of a line that arrived in two deliveries, with their quantities', async () => {
    await openOrders([ORDER([lot('QC-B1', 4, '2028-12-31'), lot('QC-B2', 2, '2029-03-31')], 6)]);
    const block = await screen.findByTestId('po-lots-41-92');
    expect(block.textContent).toContain('QC-B1');
    expect(block.textContent).toContain('QC-B2');
    expect(block.textContent).toContain('Lots received: 2');
    expect(block.textContent).toContain('6 boxes');
    // the line's own last-lot column is still there; the list is what completes it
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says so when the lots do not add up to what the line received', async () => {
    // 4 boxes + 1 box of a 20-tablet pack = 100 tablets; the line stands for 6 boxes = 120 tablets
    await openOrders([ORDER([lot('QC-B1', 4, '2028-12-31'), lot('QC-B2', 1, '2029-03-31')], 6)]);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toMatch(/add up to 100 tablets but the line stands for 120/);
  });

  it('does not cry wolf when the tablets do not divide into whole boxes', async () => {
    // seven tablets of a ten-tablet box, then one more: 0.7 + 0.1 of a box is 0.7999999999999999 as decimals,
    // against a line that stands for 0.8 - the same eight tablets. Comparing boxes as decimals turned a correct
    // shelf into a red line, and a warning that fires when the numbers agree is one people learn to ignore.
    const seven = { ...lot('QC-LOOSE-1', 0, '2028-12-31'), boxes: 0, loose_units: 7, units_per_box: 10 };
    const one = { ...lot('QC-LOOSE-2', 0, '2028-12-31'), boxes: 0, loose_units: 1, units_per_box: 10 };
    await openOrders([ORDER([seven, one], 0.8)]);
    const block = await screen.findByTestId('po-lots-41-92');
    expect(screen.queryByRole('alert')).toBeNull();
    expect(block.textContent).toContain('8 tablets');
  });

  it('says a received line has no receipts recorded instead of saying nothing', async () => {
    // the demo seed's PO-2026-0101 is 'received' with 100 boxes on the line and no purchase movement at all:
    // an order that says it took stock in and cannot show a single lot has to say so out loud
    const seeded = ORDER([], 100);
    seeded.items = [seeded.items[0], { ...seeded.items[1], quantity_received: 100, receipt_lots: [] }];
    await openOrders([seeded]);
    const note = await screen.findByTestId('po-no-lots-41-92');
    expect(note.textContent).toMatch(/Received, but no receipts are recorded in the ledger/);
    expect(screen.queryByTestId('po-lots-41-92')).toBeNull();
  });

  it('shows nothing extra for an order that received nothing', async () => {
    const empty = ORDER([], 0);
    empty.status = 'pending';
    empty.items = empty.items.map((i: any) => ({ ...i, quantity_received: 0, receipt_lots: [] }));
    await openOrders([empty]);
    expect(screen.queryByTestId('po-lots-41-92')).toBeNull();
  });
});
