import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';

const base = {
  cap: 10, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: null, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 100, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 100, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};
const view = (over = {}) => render(<AppProvider><POSTotalsPanel {...base} {...over} /></AppProvider>);

describe('POSTotalsPanel', () => {
  it('completes the sale from the button and from Enter in the paid field', () => {
    const onComplete = vi.fn();
    view({ onComplete });
    fireEvent.click(screen.getByRole('button', { name: /F9/ }));
    fireEvent.keyDown(document.querySelector('input[placeholder="100"]') as HTMLInputElement, { key: 'Enter' });
    expect(onComplete).toHaveBeenCalledTimes(2);
  });

  it('disables completion when blocked', () => {
    view({ blocked: true });
    expect(screen.getByRole('button', { name: /F9/ })).toBeDisabled();
  });

  it('switches payment method and shows the wallet fee only when there is one', () => {
    const setPaymentMethod = vi.fn();
    const { rerender } = view({ setPaymentMethod });
    fireEvent.click(screen.getByRole('button', { name: /Visa|فيزا/ }));
    expect(setPaymentMethod).toHaveBeenCalledWith('card');
    expect(screen.queryByText(/Wallet fee|رسوم المحفظة/)).toBeNull();
    rerender(<AppProvider><POSTotalsPanel {...base} walletFee={2} paymentMethod="wallet" /></AppProvider>);
    expect(screen.getByText(/Wallet fee|رسوم المحفظة/)).toBeInTheDocument();
  });

  it('flags a discount over the limit', () => {
    view({ overCap: true, discountPct: 30 });
    expect(document.querySelector('.text-rose-600')).not.toBeNull();
  });
});
