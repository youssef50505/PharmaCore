import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

/**
 * A barcode arrives as keystrokes, so where they land is the whole problem.
 *
 * With the cashier on a quantity cell, a 13-digit pack code used to type itself into that cell and the scanner's Enter
 * moved to the next cell: a wrong quantity, on the bill, with nothing on the screen saying so. These two tests are the
 * guard: a burst never changes the quantity, and typing at human speed still does.
 */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Batchol 500', name_ar: 'باتشول', brand_name: '', active_ingredient: '', barcode: '555', category: 'x',
  manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 25,
  margin_percent: 25, min_stock: 0, storage_requirements: '', image_url: '', strips_per_box: 1, tablets_per_strip: 1,
  available_tablets: 400, requires_prescription: false, is_active: true, available_quantity: 20, expired_quantity: 0,
  is_low_stock: false, nearest_expiry: '2028-01-01', nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false,
  batches: [],
};

const SCANNED_CODE = '6221001234567';

function stubServer() {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: any) => {
      const method = (init?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/sales/line-price')) {
        const params = new URL(url, 'http://till.local').searchParams;
        const quantity = Number(params.get('quantity') || 0);
        return Promise.resolve(json(200, { unit_price: 25, line_total: Math.round(25 * quantity * 100) / 100, branch_id: Number(params.get('branch_id')) }));
      }
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/sales') && method === 'POST') return Promise.resolve(json(200, { id: 91, invoice_number: 'INV-91', total_amount: 25, items: [] }));
      if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    })
  );
}

const renderPOS = async () => {
  render(
    <AppProvider>
      <POSPage />
    </AppProvider>
  );
  await screen.findByRole('button', { name: /فاتورة جديدة/ });
};

/** One line on the bill, so the grid has a quantity cell with focus in it. */
const addOneBox = async () => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: '555' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  return (await screen.findByLabelText(/باتشول - العلب/)) as HTMLInputElement;
};

describe('a scanned barcode at the till', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('never lands in the quantity cell it was scanned into', async () => {
    stubServer();
    await renderPOS();
    const boxCell = await addOneBox();
    expect(boxCell.value).toBe('1');

    boxCell.focus();
    // a scanner's cadence: a few milliseconds between characters, Enter at the end
    let now = 1_000;
    const clock = vi.spyOn(Date, 'now').mockImplementation(() => now);
    for (const char of SCANNED_CODE) {
      const notPrevented = fireEvent.keyDown(boxCell, { key: char });
      // a key the till did not stop reaches the field, exactly as the browser would deliver it
      if (notPrevented) fireEvent.change(boxCell, { target: { value: boxCell.value + char } });
      now += 5;
    }
    const enterNotPrevented = fireEvent.keyDown(boxCell, { key: 'Enter' });
    clock.mockRestore();

    // the scanner's Enter must not move the grid to the next cell
    expect(enterNotPrevented).toBe(false);
    // the quantity is exactly what the cashier had, and the scan is answered as an unregistered barcode
    await waitFor(() => expect((screen.getByLabelText(/باتشول - العلب/) as HTMLInputElement).value).toBe('1'));
    expect(await screen.findByText(/الباركود ده مش مسجل عندك/)).toBeInTheDocument();
  });

  it('takes a quantity typed over a select-all (Ctrl+A then a digit)', async () => {
    stubServer();
    await renderPOS();
    const boxCell = await addOneBox();
    boxCell.focus();

    let now = 9_000;
    const clock = vi.spyOn(Date, 'now').mockImplementation(() => now);
    // the e2e's own sequence, and a cashier's: select the cell's number, then type over it
    const selectAll = fireEvent.keyDown(boxCell, { key: 'a', ctrlKey: true });
    if (selectAll) fireEvent.change(boxCell, { target: { value: '1' } }); // select-all changes no text
    now += 20;
    const typed = fireEvent.keyDown(boxCell, { key: '2' });
    // a key the till did not stop reaches the field; a swallowed one never does
    if (typed) fireEvent.change(boxCell, { target: { value: '2' } });
    clock.mockRestore();

    await waitFor(() => expect((screen.getByLabelText(/باتشول - العلب/) as HTMLInputElement).value).toBe('2'));
    expect(screen.queryByText(/الباركود ده مش مسجل عندك/)).not.toBeInTheDocument();
  });

  it('still takes a quantity typed at human speed', async () => {
    stubServer();
    await renderPOS();
    const boxCell = await addOneBox();
    boxCell.focus();
    fireEvent.change(boxCell, { target: { value: '' } });

    let now = 5_000;
    const clock = vi.spyOn(Date, 'now').mockImplementation(() => now);
    for (const char of '12') {
      fireEvent.keyDown(boxCell, { key: char });
      fireEvent.change(boxCell, { target: { value: boxCell.value + char } });
      now += 250;
    }
    clock.mockRestore();

    await waitFor(() => expect((screen.getByLabelText(/باتشول - العلب/) as HTMLInputElement).value).toBe('12'));
    expect(screen.queryByText(/الباركود ده مش مسجل عندك/)).not.toBeInTheDocument();
  });
});
