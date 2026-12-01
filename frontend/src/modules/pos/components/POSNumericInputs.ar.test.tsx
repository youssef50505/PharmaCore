import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSSplitPayments } from '@/modules/pos/components/POSSplitPayments';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';
import { SaleRecord } from '@/shared/types';

const SALE = {
  id: 7, invoice_number: 'INV-2026-0007', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: null, customer_name_en: '', customer_name_ar: '', cashier_id: 1, cashier_name_en: 'O', cashier_name_ar: 'ع',
  subtotal: 150, discount_amount: 0, tax_amount: 0, total_amount: 150, total_cost: 100, profit: 50,
  amount_paid: 150, change_amount: 0, payment_method: 'cash', status: 'completed',
  loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '', created_at: '2026-11-27T12:00:00Z',
  items: [{ id: 1, medicine_id: 10, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', batch_number: 'B1', quantity: 2, returned_quantity: 0, unit: 'box', unit_price: 75, unit_cost: 50, line_total: 150, line_cost: 100 }],
} as unknown as SaleRecord;

const ADMIN = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };
const MED = {
  id: 7, name_en: 'Panadol', name_ar: 'بانادول', strength: '500mg', dosage_form: 'tab', selling_price: 30, strips_per_box: 2, tablets_per_strip: 5,
  batches: [{ id: 12, branch_id: 1, status: 'active', days_left: 400, batch_number: 'NEW', expiry_date: '2028-01-01' }],
};

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'ar');
  localStorage.setItem('pharmacore_token', 'tok');
});

describe('POS numeric fields on an Arabic keyboard', () => {
  it('split-payment amount accepts Arabic-Indic digits', () => {
    const setLegs = vi.fn();
    render(<AppProvider><POSSplitPayments legs={[{ method: 'cash', amount: '' }, { method: 'card', amount: '' }]} setLegs={setLegs} amountDue={100} /></AppProvider>);
    fireEvent.change(screen.getByLabelText('مبلغ الدفعة 1'), { target: { value: '٦٠' } });
    expect(setLegs).toHaveBeenCalledWith([{ method: 'cash', amount: '٦٠' }, { method: 'card', amount: '' }]);
  });

  it('return quantity accepts Arabic-Indic digits and still clamps to what is left', () => {
    render(<AppProvider><POSReturnModal sale={SALE} onClose={() => {}} onDone={() => {}} /></AppProvider>);
    const qty = screen.getByDisplayValue('0');
    fireEvent.change(qty, { target: { value: '٢' } });
    expect(screen.getByDisplayValue('2')).toBeInTheDocument();
    fireEvent.change(screen.getByDisplayValue('2'), { target: { value: '٩' } });
    expect(screen.getByDisplayValue('2')).toBeInTheDocument(); // left is 2
  });

  it('receipt copies accept Arabic-Indic digits, clamped 1-10', () => {
    render(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={() => {}} /></AppProvider>);
    const copies = screen.getByDisplayValue('1');
    fireEvent.change(copies, { target: { value: '٣' } });
    expect(screen.getByDisplayValue('3')).toBeInTheDocument();
    fireEvent.change(screen.getByDisplayValue('3'), { target: { value: '٩٩' } });
    expect(screen.getByDisplayValue('10')).toBeInTheDocument();
  });

  it('return invoice quantity and price accept Arabic-Indic digits and are sent as numbers', async () => {
    const posts: Record<string, unknown>[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      if (url.includes('/api/returns') && init?.method === 'POST') { posts.push(JSON.parse(String(init.body))); return Promise.resolve(json(200, { return_number: 'RET-1', refund_amount: 0 })); }
      return Promise.resolve(json(200, {}));
    }));
    render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
    fireEvent.change(screen.getByPlaceholderText(/ابحث بالاسم|Search by name/), { target: { value: 'pana' } });
    fireEvent.click(await screen.findByRole('button', { name: /Panadol|بانادول/ }));
    fireEvent.change(screen.getByDisplayValue('1'), { target: { value: '٣' } });
    fireEvent.change(screen.getByDisplayValue('30'), { target: { value: '٤٥٫٥' } });
    fireEvent.click(screen.getByRole('button', { name: /تأكيد المرتجع|Confirm return/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    const lines = posts[0].items as { quantity: number; unit_price: number }[];
    expect(lines[0].quantity).toBe(3);
    expect(lines[0].unit_price).toBe(45.5);
  });
});
