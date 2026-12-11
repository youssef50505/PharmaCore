import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';

/**
 * The compact band replaces the whole three-card panel at every height the till is really used at
 * (1366x768, 1280x720 and 1024x768 all match COMPACT_QUERY in POSPage). It used to return before the
 * split-payment control and the two credit notes were rendered, so at those sizes the cashier lost the
 * way to split a tender and lost the "credit needs a registered customer" warning entirely.
 * These tests pin the controls inside the band itself, so they cannot silently disappear again.
 */
const base = {
  cap: 10, maxDiscount: 5, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: null, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 92, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 92, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};
const view = (over = {}) => render(<AppProvider><POSTotalsPanel {...base} compact {...over} /></AppProvider>);

describe('the compact band keeps every payment control', () => {
  it('renders the band, not the three cards', () => {
    view({ setLegs: vi.fn(), legs: [] });
    expect(screen.getByTestId('pos-totals-band')).toBeInTheDocument();
  });

  it('offers split payment and starts two legs from it', () => {
    const setLegs = vi.fn();
    view({ setLegs, legs: [], paymentMethod: 'cash' });
    const btn = screen.getByRole('button', { name: /Split payment|تقسيم الدفع/ });
    fireEvent.click(btn);
    expect(setLegs).toHaveBeenCalledTimes(1);
    const legs = setLegs.mock.calls[0][0];
    expect(legs).toHaveLength(2);
    expect(legs[0]).toEqual({ method: 'cash', amount: '' });
    expect(legs[1]).toEqual({ method: 'card', amount: '' });
  });

  it('shows no split control when the till cannot split, exactly like the full panel', () => {
    view({ legs: [] });
    expect(screen.queryByRole('button', { name: /Split payment|تقسيم الدفع/ })).toBeNull();
  });

  it('warns that a credit sale needs a registered customer', () => {
    view({ setLegs: vi.fn(), legs: [], paymentMethod: 'credit', underpaid: true, diff: -92 });
    expect(screen.getByTestId('credit-needs-customer')).toBeInTheDocument();
  });

  it('says the unpaid part goes on the customer account once a customer is picked', () => {
    view({
      setLegs: vi.fn(), legs: [], paymentMethod: 'credit',
      selectedCustomer: { loyalty_points: 0 }, underpaid: true, diff: -52, amountPaid: '40',
    });
    expect(screen.getByTestId('credit-note')).toBeInTheDocument();
  });

  it('keeps the discount input usable and the net live in the band', () => {
    const setInvoiceDiscount = vi.fn();
    view({ setLegs: vi.fn(), legs: [], setInvoiceDiscount });
    const input = screen.getByLabelText(/الخصم|Discount/);
    fireEvent.change(input, { target: { value: '5' } });
    expect(setInvoiceDiscount).toHaveBeenCalledWith(5);
    expect(screen.getByTestId('pos-net-row')).toBeInTheDocument();
  });
});
