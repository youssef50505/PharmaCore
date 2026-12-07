import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

/** The caption under the QR is printed on the paper the customer takes home, so it has to speak the slip's language:
 *  an Arabic slip with an English caption is the kind of thing nobody notices until someone reads a printed sheet.
 *  `pick()` takes the English word first, and this test holds the call site to that order (#1773). */
vi.mock('@/shared/lib/qrCode', () => ({
  qrToDataURL: vi.fn(async () => 'data:image/png;base64,AAAA'),
}));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const MED = {
  id: 10, name_en: 'Ibuprofen', name_ar: 'إيبوبروفين', brand_name: '', active_ingredient: '', barcode: '111', category: 'x',
  manufacturer: 'm', dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30,
  margin_percent: 30, min_stock: 0, storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10,
  available_tablets: 200, requires_prescription: false, is_active: true, available_quantity: 10, expired_quantity: 0,
  is_low_stock: false, nearest_expiry: '2028-01-01', nearest_batch_number: 'B1', days_to_expiry: 400,
  is_near_expiry: false, batches: [],
} as unknown as MedicineItem;

const SALE = {
  id: 77, invoice_number: 'INV-77', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: null, cashier_id: 1, cashier_name_en: 'Owner', cashier_name_ar: 'المدير',
  subtotal: 30, discount_amount: 0, tax_amount: 0, total_amount: 30, total_cost: 20, profit: 10,
  amount_paid: 30, change_amount: 0, payment_method: 'cash', status: 'completed',
  loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '', created_at: '2026-12-07T06:10:00Z',
  items: [{ id: 1, medicine_id: 10, medicine_name_en: 'Ibuprofen', medicine_name_ar: 'إيبوبروفين',
            batch_number: 'B1', quantity: 1, unit_price: 30, unit_cost: 20, discount_amount: 0, line_total: 30 }],
};

function stubServer() {
  const keys: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) return Promise.resolve(linePriceAnswer(url, [MED]));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/einvoice/sales/')) {
      return Promise.resolve(json(200, {
        state: 'ok', state_detail: '', eta_uuid: 'a'.repeat(64), qr_tlv: 'QRDATA', eta_status: 'valid',
        identity: { seller_name: 'صيدلية النور', address: 'El Geish, 12, Ismailia', rin: '774552901', branch_code: '0', pos_serial: 'POS-1' },
      }));
    }
    if (url.includes('/api/sales') && method === 'POST') {
      keys.push(String((init.headers as Record<string, string>)['Idempotency-Key']));
      return Promise.resolve(json(200, SALE));
    }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return { keys };
}

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

const ringItUp = async (server: { keys: string[] }) => {
  await waitFor(() => expect(server.keys.length).toBeGreaterThanOrEqual(0));
  for (let attempt = 0; attempt < 40 && server.keys.length < 1; attempt += 1) {
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 50));
  }
  expect(server.keys).toHaveLength(1);
};

describe('the QR caption on the printed slip', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('speaks Arabic on an Arabic slip', async () => {
    const server = stubServer();
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByRole('button', { name: /فاتورة جديدة/ });
    await scan('111');
    await ringItUp(server);
    const dialog = await screen.findByRole('dialog', { name: /إيصال البيع/ });
    expect(dialog).toBeTruthy();
    await screen.findByAltText('QR الإيصال الإلكتروني');
    // the caption used to say "إيصال إلكتروني — ETA", which put a Latin acronym on an Arabic slip; it now names the
    // authority in Arabic (shared/pdf.RECEIPT_QR_CAPTION["ar"]), which is what the printed sheet carries
    expect(screen.getByText('إيصال إلكتروني — مصلحة الضرائب')).toBeTruthy();
    expect(screen.queryByText('E-invoice — ETA')).toBeNull();
  });
});
