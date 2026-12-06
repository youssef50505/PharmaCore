import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { SaleRecord } from '@/shared/types';

/** The paper the customer takes home for a credit sale. */
const CREDIT_SALE: SaleRecord = {
  id: 501,
  invoice_number: 'INV-2026-0091',
  branch_id: 1,
  branch_name_en: 'Main Branch',
  branch_name_ar: 'الفرع الرئيسي',
  customer_id: 7,
  customer_name_en: 'Hassan Ali',
  customer_name_ar: 'حسن علي',
  cashier_id: 1,
  cashier_name_en: 'Dr. Omar',
  cashier_name_ar: 'د. عمر',
  subtotal: 34,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 34,
  total_cost: 20,
  profit: 14,
  amount_paid: 10, // ten pounds handed over at the counter, the rest on the account
  change_amount: 0,
  payment_method: 'credit',
  status: 'completed',
  loyalty_points_earned: 0,
  loyalty_points_redeemed: 0,
  notes: '',
  created_at: '2026-12-06T09:00:00Z',
  items: [
    {
      id: 1,
      medicine_id: 10,
      medicine_name_en: 'Panadol Extra',
      medicine_name_ar: 'بنادول إكسترا',
      batch_number: 'B-99',
      quantity: 1,
      unit_price: 34,
      unit_cost: 20,
      discount_amount: 0,
      line_total: 34,
    },
  ],
};

const CASH_SALE: SaleRecord = { ...CREDIT_SALE, id: 502, payment_method: 'cash', amount_paid: 34, change_amount: 0 };

describe('POSReceiptModal credit sale: what stays on the account', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    delete window.pharmacoreDesktop;
  });

  afterEach(() => {
    delete window.pharmacoreDesktop;
  });

  it('says how much the customer still owes instead of leaving them to subtract', () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={CREDIT_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.getByText(/On account/i)).toBeInTheDocument();
    expect(screen.getByText(/EGP 24\.00/)).toBeInTheDocument();
  });

  it('says it in Arabic too, for the customer holding the slip', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    render(
      <AppProvider>
        <POSReceiptModal sale={CREDIT_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    const row = screen.getByTestId('on-account');
    expect(row.textContent).toContain('على الحساب');
    expect(row.textContent).toContain('٢٤'); // the amount in Arabic-Indic digits, as the rest of the slip prints it
  });

  it('carries the account balance before and after the invoice, so the slip matches the customer record', () => {
    // #1473: the slip said what this invoice put on the account and never what the account stood at, so a customer
    // carrying 95.00 who is billed 68.00 walked out with a slip saying 68.00 and a record saying 163.00
    const withBalance: SaleRecord = { ...CREDIT_SALE, customer_debt_before: 95, customer_debt_balance: 163 };
    render(
      <AppProvider>
        <POSReceiptModal sale={withBalance} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.getByTestId('balance-before').textContent).toContain('Balance before');
    expect(screen.getByTestId('balance-before').textContent).toContain('EGP 95.00');
    expect(screen.getByTestId('balance-after').textContent).toContain('Balance after');
    expect(screen.getByTestId('balance-after').textContent).toContain('EGP 163.00');
  });

  it('prints the balance in Arabic for the customer holding the slip', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const withBalance: SaleRecord = { ...CREDIT_SALE, customer_debt_before: 95, customer_debt_balance: 163 };
    render(
      <AppProvider>
        <POSReceiptModal sale={withBalance} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.getByTestId('balance-after').textContent).toContain('الرصيد بعد الفاتورة');
    expect(screen.getByTestId('balance-after').textContent).toContain('١٦٣');
  });

  it('shows no balance rows when the server did not send them (an older sale from the history)', () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={CREDIT_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.queryByTestId('balance-after')).toBeNull();
    expect(screen.queryByTestId('balance-before')).toBeNull();
  });

  it('a cash sale has no on-account line', () => {
    render(
      <AppProvider>
        <POSReceiptModal sale={CASH_SALE} shop={{}} onClose={() => {}} />
      </AppProvider>
    );
    expect(screen.queryByText(/On account/i)).not.toBeInTheDocument();
  });
});
