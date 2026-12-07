import React from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { SaleRecord } from '@/shared/types';

/** The layout of the paper itself on an 80mm roll: the seller block, each shop name whole, and a date that cannot be
 *  read two ways (#1773). The state notice, the UUID and the QR belong to the ETA notice block and are tested there. */
const SALE: SaleRecord = {
  id: 603,
  invoice_number: 'INV-2026-0104',
  branch_id: 1,
  branch_name_en: 'Main Branch',
  branch_name_ar: 'الفرع الرئيسي',
  customer_id: null,
  cashier_id: 1,
  cashier_name_en: 'Dr. Omar',
  cashier_name_ar: 'د. عمر',
  subtotal: 68,
  discount_amount: 0,
  tax_amount: 0,
  total_amount: 68,
  total_cost: 40,
  profit: 28,
  amount_paid: 68,
  change_amount: 0,
  payment_method: 'cash',
  status: 'completed',
  loyalty_points_earned: 0,
  loyalty_points_redeemed: 0,
  notes: '',
  created_at: '2026-12-07T06:10:00Z',
  items: [
    {
      id: 1,
      medicine_id: 10,
      medicine_name_en: 'Panadol Extra',
      medicine_name_ar: 'بنادول إكسترا',
      batch_number: 'B-99',
      quantity: 1,
      unit_price: 68,
      unit_cost: 40,
      discount_amount: 0,
      line_total: 68,
    },
  ],
};

const SHOP = { pharmacy_name_en: 'PharmaCore Care', pharmacy_name_ar: 'صيدلية فارما كور' };
const IDENTITY = { seller_name: 'صيدلية فارما كور', address: 'El Geish, 12, Ismailia, Ismailia', rin: '774552901', branch_code: '0', pos_serial: 'POS-1' };

const renderModal = (props: Partial<React.ComponentProps<typeof POSReceiptModal>> = {}) =>
  render(
    <AppProvider>
      <POSReceiptModal sale={SALE} shop={SHOP} onClose={() => {}} {...props} />
    </AppProvider>
  );

describe('POSReceiptModal: the paper layout', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('prints the seller block: address, registration, branch and till', () => {
    renderModal({ etaIdentity: IDENTITY });
    const block = screen.getByTestId('eta-identity');
    expect(block.textContent).toContain('El Geish, 12, Ismailia, Ismailia');
    expect(block.textContent).toContain('774552901');
    expect(block.textContent).toContain('0');
    expect(block.textContent).toContain('POS-1');
    // the number and the code are the ETA notice's, so the seller block carries neither
    expect(block.querySelectorAll('img')).toHaveLength(0);
  });

  it('prints no seller block when the endpoint sent none', () => {
    renderModal();
    expect(screen.queryByTestId('eta-identity')).toBeNull();
  });

  it('prints each shop name whole, on its own line', () => {
    renderModal();
    const ar = screen.getByTestId('slip-shop-name-ar');
    const en = screen.getByTestId('slip-shop-name-en');
    expect(ar.textContent?.trim()).toBe('صيدلية فارما كور');
    expect(en.textContent?.trim()).toBe('PharmaCore Care');
    expect(ar.getAttribute('dir')).toBe('rtl');
  });

  it('prints the date with the month name and the clock time', () => {
    renderModal();
    const issued = screen.getByTestId('slip-issued-at').textContent || '';
    expect(issued).toContain('ديسمبر');
    expect(issued).toContain('٢٠٢٦');
    expect(issued).toMatch(/[٠-٩]{1,2}:[٠-٩]{2}/);
    expect(issued).not.toMatch(/[٠-٩]{4}\//);
  });

  it('marks the slip so the print stylesheet gives it the whole roll', () => {
    const { container } = renderModal();
    expect(container.querySelectorAll('.print-slip').length).toBeGreaterThan(0);
  });
});
