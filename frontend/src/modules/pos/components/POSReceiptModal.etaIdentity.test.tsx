import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { SaleRecord } from '@/shared/types';

// #2025: a tax document that has already been handed to a customer may not change its identity because the
// settings were edited afterwards. The sale carries the identity it was issued with; the settings only fill in
// for a sale issued before the freeze.
const SALE: SaleRecord = {
  id: 7,
  invoice_number: 'INV-2026-0700',
  branch_id: 2,
  branch_name_en: 'Second Branch',
  branch_name_ar: 'الفرع التاني',
  customer_id: null,
  customer_name_en: '',
  customer_name_ar: '',
  cashier_id: 1,
  cashier_name_en: 'Dr. Omar',
  cashier_name_ar: 'د. عمر',
  subtotal: 40,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 40,
  amount_paid: 40,
  change_amount: 0,
  payment_method: 'cash',
  status: 'completed',
  created_at: '2026-12-07T10:00:00',
  items: [],
} as unknown as SaleRecord;

const renderReceipt = (props: Partial<React.ComponentProps<typeof POSReceiptModal>>) =>
  render(
    <AppProvider>
      <POSReceiptModal sale={SALE} shop={{ tax_number: '111111111' }} onClose={() => {}} {...props} />
    </AppProvider>
  );

describe('the receipt prints the identity the invoice was issued with', () => {
  it('prints the stored tax number, not the one in the settings now', () => {
    renderReceipt({ etaIdentity: { rin: '774552901', branch_code: 'BR-ISSUED', pos_serial: 'POS-ISSUED' } });
    expect(screen.getByText('774552901')).toBeTruthy();
    expect(screen.queryByText('111111111')).toBeNull();
  });

  it('falls back to the settings for a sale issued before the identity was frozen', () => {
    renderReceipt({ etaIdentity: { rin: '', branch_code: '', pos_serial: '' } });
    expect(screen.getByText('111111111')).toBeTruthy();
  });
});
