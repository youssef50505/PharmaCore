import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { POSInsurancePicker } from '@/modules/pos/components/POSInsurancePicker';
import { SaleRecord } from '@/shared/types';

const SALE = {
  id: 1, invoice_number: 'INV-1', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: null, customer_name_en: '', customer_name_ar: '', cashier_id: 1, cashier_name_en: 'O', cashier_name_ar: 'ع',
  subtotal: 100, discount_amount: 0, tax_amount: 0, total_amount: 100, total_cost: 50, profit: 50, amount_paid: 100, change_amount: 0,
  payment_method: 'cash', status: 'completed', loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '',
  created_at: '2026-11-27T12:00:00Z',
  insurance: { company_name_en: 'MedLife', company_name_ar: 'ميدلايف', coverage_pct: 80, company_share: 80, customer_share: 20 },
  items: [{ id: 1, medicine_id: 1, medicine_name_en: 'P', medicine_name_ar: 'ب', batch_number: 'B1', quantity: 2, unit_price: 50, unit_cost: 25, discount_amount: 0, line_total: 100 }],
} as unknown as SaleRecord;

describe('POS i18n digits (TC-POS-I18N-01..03)', () => {
  beforeEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

  it('TC-POS-I18N-01: Arabic receipt shows the insurance coverage in Arabic-Indic digits', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={() => {}} /></AppProvider>);
    const row = screen.getByText(/تغطية/);
    expect(row.textContent).toContain('٨٠');
    expect(row.textContent).not.toMatch(/[0-9]/);
  });

  it('TC-POS-I18N-02: English receipt keeps Latin digits and the % sign', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><POSReceiptModal sale={SALE} shop={{}} onClose={() => {}} /></AppProvider>);
    expect(screen.getByText(/Covered by/).textContent).toContain('80%');
  });

  it('TC-POS-I18N-03: insurance picker option shows the coverage percent in Arabic digits in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><POSInsurancePicker policies={[{ id: 1, label: 'MedLife', pct: 80, limit: null, member_no: 'M1' }]} value="" onChange={() => {}} total={200} /></AppProvider>);
    const opt = screen.getByRole('option', { name: /M1/ });
    expect(opt.textContent).toContain('٨٠');
    expect(opt.textContent).not.toMatch(/80/);
  });
});
