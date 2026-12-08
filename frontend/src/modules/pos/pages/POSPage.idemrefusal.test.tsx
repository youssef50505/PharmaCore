import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json, linePriceAnswer } from '@/test/helpers';
import { MedicineItem } from '@/shared/types';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

const med = (id: number, name: string, barcode: string): MedicineItem => ({
  id, name_en: name, name_ar: name, brand_name: '', active_ingredient: '', barcode, category: 'x', manufacturer: 'm',
  dosage_form: 'Tablet', strength: '', package_size: '', purchase_price: 20, selling_price: 30, margin_percent: 30, min_stock: 0,
  storage_requirements: '', image_url: '', strips_per_box: 2, tablets_per_strip: 10, available_tablets: 200, requires_prescription: false,
  is_active: true, available_quantity: 10, expired_quantity: 0, is_low_stock: false, nearest_expiry: '2028-01-01',
  nearest_batch_number: 'B1', days_to_expiry: 400, is_near_expiry: false, batches: [],
} as MedicineItem);

const MED = med(10, 'Ibuprofen', '111');
const MED2 = med(11, 'Augmentin', '222');

/**
 * The server refuses the sale with one of the three idempotency answers, and the till has to say which one it is:
 * the first call is still running (wait, do not resend), the key already belongs to a recorded invoice (check the
 * list), or nobody knows whether it was saved (check the list before repeating it).
 */
function stubServer(refusal: { status: number; code: string; detail_ar: string }) {
  const keys: string[] = [];
  const priced: string[] = [];
  const listReads: number[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = (init?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/sales/line-price')) { priced.push(url); return Promise.resolve(linePriceAnswer(url, [MED, MED2])); }
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED, MED2]));
    if (url.includes('/api/sales') && method === 'POST') {
      keys.push(String((init.headers as Record<string, string>)['Idempotency-Key']));
      return Promise.resolve(json(refusal.status, { code: refusal.code, detail: refusal.code, detail_ar: refusal.detail_ar }));
    }
    // the day's list, re-read after a refusal so the invoice the server holds is on screen
    if (/\/api\/sales(\?|$)/.test(url) && method === 'GET') { listReads.push(keys.length); return Promise.resolve(json(200, [{ id: 77, invoice_number: 'INV-77', total_amount: 30, items: [] }])); }
    if (url.includes('/api/shifts/current')) return Promise.resolve(json(200, { shift: { id: 1, status: 'open' } }));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  return { keys, priced, listReads };
}

const renderPOS = async () => {
  render(<AppProvider><POSPage /></AppProvider>);
  await screen.findByRole('button', { name: /فاتورة جديدة/ });
};

const scan = async (code: string) => {
  fireEvent.keyDown(window, { key: '/' });
  const input = await screen.findByPlaceholderText(/امسح الباركود|Scan barcode/);
  fireEvent.change(input, { target: { value: code } });
  fireEvent.keyDown(input, { key: 'Enter' });
};

const complete = async (server: { keys: string[]; priced: string[] }, expectedKeys: number) => {
  await waitFor(() => expect(server.priced.length).toBeGreaterThan(0));
  for (let attempt = 0; attempt < 40 && server.keys.length < expectedKeys; attempt += 1) {
    fireEvent.keyDown(window, { key: 'F9' });
    await new Promise((r) => setTimeout(r, 50));
  }
  expect(server.keys).toHaveLength(expectedKeys);
};

const completeButton = () => screen.getByRole('button', { name: /إتمام البيع|Complete sale|جاري الحفظ|Saving/ });

describe('the till tells the three idempotency refusals apart', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    sessionStorage.clear();
  });

  it('a 409 says the first call is still running, and the button waits instead of resending', async () => {
    const server = stubServer({ status: 409, code: 'idempotency_request_in_progress', detail_ar: 'الفاتورة دي بتتسجل دلوقتي. استنى ثانية وجرّب تاني.' });
    await renderPOS();
    await scan('111');
    await complete(server, 1);

    const banner = await screen.findByTestId('idempotency-banner');
    expect(banner).toHaveAttribute('data-kind', 'in-progress');
    expect(banner).toHaveTextContent('الفاتورة دي بتتسجل دلوقتي');
    expect(completeButton()).toBeDisabled();
  });

  it('a 422 says the invoice is recorded already, and re-reads the day\'s list', async () => {
    const server = stubServer({ status: 422, code: 'idempotency_key_reused', detail_ar: 'الفاتورة دي اتسجلت خلاص.' });
    await renderPOS();
    await scan('111');
    await complete(server, 1);

    const banner = await screen.findByTestId('idempotency-banner');
    expect(banner).toHaveAttribute('data-kind', 'recorded');
    expect(banner).toHaveTextContent('الفاتورة دي اتسجلت خلاص');
    // the list is re-read after the refusal: the invoice the server holds is on screen, not in the cashier's memory
    await waitFor(() => expect(server.listReads.some((n) => n >= 1)).toBe(true));
    expect(completeButton()).toBeDisabled();
  });

  it('the cashier is told, on the screen itself, to check the list before ringing the same invoice again', async () => {
    stubServer({ status: 422, code: 'idempotency_key_reused', detail_ar: 'الفاتورة دي اتسجلت خلاص.' });
    await renderPOS();
    // no refusal needed: the sentence covers the app closed in the middle of a sale, which leaves no banner at all
    expect(screen.getByText(/راجع القايمة قبل ما تعيد/)).toBeInTheDocument();
  });
});
