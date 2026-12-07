/** What the printed slip says about the e-invoice: the UUID always when the outbox holds a row (#1780). */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import type { SaleRecord } from '@/shared/types';

const SALE = {
  id: 501, invoice_number: 'INV-2026-0091', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: 7, customer_name_en: 'Hassan Ali', customer_name_ar: 'حسن علي', cashier_id: 1,
  cashier_name_en: 'Dr. Omar', cashier_name_ar: 'د. عمر', subtotal: 34, discount_amount: 0, tax_amount: 0,
  total_amount: 34, total_cost: 20, profit: 14, amount_paid: 34, change_amount: 0, payment_method: 'cash',
  status: 'completed', loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '',
  created_at: '2026-12-06T09:00:00Z',
  items: [{ id: 1, medicine_id: 10, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا',
            quantity: 2, unit: 'box', unit_price: 17, line_total: 34, batch_number: 'LOT-9' }],
} as unknown as SaleRecord;

const UUID = 'c1f0a9d34b6e47f0a2c58d1e9b7f3a4c6d8e0f2a4b6c8d0e2f4a6b8c0d2e4f60';

function renderSlip(props: { etaUuid?: string }) {
  return render(
    <AppProvider>
      <POSReceiptModal sale={SALE} shop={{}} onClose={() => {}} {...props} />
    </AppProvider>,
  );
}

describe('POSReceiptModal e-invoice reference', () => {
  it('prints the UUID whenever the outbox holds a row, so the sale can be found at ETA', () => {
    renderSlip({ etaUuid: UUID });
    const line = screen.getByTestId('eta-uuid');
    expect(line.getAttribute('dir')).toBe('ltr');
    // the break is fixed at four lines of sixteen (#1826 follow-up), not wherever the roll happens to end
    const chunks = Array.from(line.querySelectorAll('bdi')).map((l) => l.textContent || '');
    expect(chunks).toEqual([0, 1, 2, 3].map((i) => UUID.slice(i * 16, i * 16 + 16)));
    expect(line.textContent?.replace(/\s/g, '')).toContain(UUID);
  });

  it('prints no UUID line when there is no row to stand behind', () => {
    renderSlip({});
    expect(screen.queryByTestId('eta-uuid')).toBeNull();
  });
});
