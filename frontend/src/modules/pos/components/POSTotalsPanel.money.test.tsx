import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';
import { computeTotals, type PosLine } from '@/modules/pos/lib/posMath';
import type { MedicineItem } from '@/shared/types';

// One basket, computed by hand and then checked twice: the till's own maths must land on the figures a
// pharmacist reconciles on paper, and the panel must show those same figures. A component test that
// only proves a number rendered would pass while the number was wrong.
//
// Basket: a box at 100.00 EGP with 10 strips of 10 tablets.
//   2 boxes  = 200.00
//   3 strips =  30.00   (a strip is a tenth of the box)
//   4 tablets =  4.00   (a tablet is a hundredth)
//   gross     = 234.00
//   line discount 4.00 + invoice discount 19.00 = 23.00 off (9.83% of the gross, inside a 10% cap)
//   taxable   = 211.00, tax 14% = 29.54
//   total     = 240.54, wallet fee 1% of 240.54 = 2.41
//   due       = 242.95
const MED = {
  id: 5, name_en: 'Panadol', name_ar: 'بنادول', selling_price: 100,
  strips_per_box: 10, tablets_per_strip: 10, available_quantity: 50, available_tablets: 5000,
  tax_treatment: 'shop',
} as unknown as MedicineItem;

const CART: PosLine[] = [{ medicine: MED, boxes: 2, strips: 3, tabs: 4, discount: 4 }];

const totals = () => computeTotals(CART, {
  invoiceDiscount: 19, redeemPoints: 0, paymentMethod: 'wallet', amountPaid: '', cap: 10, taxRatePct: 14,
});

describe('the money on the payment panel', () => {
  it('lands on the figures a pharmacist computes by hand', () => {
    const t = totals();
    expect(t.grossSubtotal).toBe(234);
    expect(t.lineDiscounts).toBe(4);
    expect(t.manualDiscount).toBe(23);
    expect(t.discountPct).toBeCloseTo(9.829, 3);
    expect(t.overCap).toBe(false);
    expect(t.taxable).toBe(211);
    expect(t.taxAmount).toBe(29.54);
    expect(t.totalDue).toBe(240.54);
    expect(t.walletFee).toBe(2.41);
    expect(t.amountDue).toBe(242.95);
    // nothing typed into the paid field means the customer paid exactly what is due
    expect(t.paidNum).toBe(242.95);
    expect(t.underpaid).toBe(false);
    expect(t.changeDue).toBe(0);
  });

  it('shows those figures on the panel, not different ones', () => {
    const t = totals();
    render(
      <AppProvider>
        <POSTotalsPanel
          cap={10} maxDiscount={t.maxDiscount} invoiceDiscount={19} setInvoiceDiscount={vi.fn()}
          overCap={t.overCap} overSubtotal={t.overSubtotal} discountPct={t.discountPct}
          selectedCustomer={null} redeemPoints={0} setRedeemPoints={vi.fn()}
          paymentMethod="wallet" setPaymentMethod={vi.fn()} amountPaid="" setAmountPaid={vi.fn()}
          paidRef={React.createRef<HTMLInputElement>()} hasCart
          amountDue={t.amountDue} taxAmount={t.taxAmount} taxRatePct={14} walletFeePct={1}
          changeDue={t.changeDue} underpaid={t.underpaid} diff={t.diff}
          grossSubtotal={t.grossSubtotal} lineDiscounts={t.lineDiscounts} loyaltyDiscount={t.loyaltyDiscount}
          walletFee={t.walletFee} blocked={false} submitting={false} onComplete={vi.fn()}
        />
      </AppProvider>,
    );
    expect(screen.getAllByText('EGP 234.00').length).toBeGreaterThan(0);
    // the tax and the fee are shown as additions, the discount as a subtraction
    expect(screen.getByText('+EGP 29.54')).toBeInTheDocument();
    expect(screen.getByText('+EGP 2.41')).toBeInTheDocument();
    // the discount row is the whole discount: line 4.00 + invoice 19.00
    expect(screen.getAllByText('-EGP 23.00').length).toBeGreaterThan(0);
    expect(screen.getAllByText('EGP 242.95').length).toBeGreaterThan(0);
  });

  it('charges no wallet fee when the customer pays cash, and shows the plain total', () => {
    const cash = computeTotals(CART, { invoiceDiscount: 19, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap: 10, taxRatePct: 14 });
    expect(cash.walletFee).toBe(0);
    expect(cash.amountDue).toBe(240.54);
    // overpaying 9.46 hands back exactly 9.46, not a rounded 9.45
    const paid = computeTotals(CART, { invoiceDiscount: 19, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '250', cap: 10, taxRatePct: 14 });
    expect(paid.changeDue).toBe(9.46);
    expect(paid.diff).toBe(9.46);
  });

  it('refuses the same basket one piaster over the cap the role may give', () => {
    // 10% of 234.00 is 23.40, and the till floors the cap to the piastre, so 23.40 is allowed and 23.41 is not
    const allowed = computeTotals(CART, { invoiceDiscount: 19.4, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap: 10 });
    expect(allowed.maxDiscount).toBe(23.4);
    expect(allowed.overCap).toBe(false);
    const refused = computeTotals(CART, { invoiceDiscount: 19.41, redeemPoints: 0, paymentMethod: 'cash', amountPaid: '', cap: 10 });
    expect(refused.overCap).toBe(true);
  });
});
