import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';

const base = {
  cap: 10, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: null, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 92, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 92, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};
const view = (over = {}) => render(<AppProvider><POSTotalsPanel {...base} {...over} /></AppProvider>);
const customer = { loyalty_points: 0 };

describe('credit (آجل) at the till', () => {
  it('offers credit as a payment method', () => {
    const setPaymentMethod = vi.fn();
    view({ setPaymentMethod });
    fireEvent.click(screen.getByRole('button', { name: /^(آجل|Credit)$/ }));
    expect(setPaymentMethod).toHaveBeenCalledWith('credit');
  });

  it('asks for a registered customer', () => {
    view({ paymentMethod: 'credit', underpaid: true, diff: -92 });
    expect(screen.getByTestId('credit-needs-customer')).toBeInTheDocument();
  });

  it('never offers credit as a split leg: the server refuses one', () => {
    view({ setLegs: vi.fn(), legs: [{ method: 'cash', amount: '40' }, { method: 'card', amount: '52' }] });
    expect(screen.queryByRole('option', { name: /^(آجل|Credit)$/ })).toBeNull();
  });

  it('shows what the customer already owes before the sale is rung, and the limit when one is set', () => {
    // #1473: a cashier could extend credit all day without ever seeing the balance he was adding to
    view({ paymentMethod: 'credit', selectedCustomer: { loyalty_points: 0, debt_balance: 95, credit_limit: 500 } });
    const row = screen.getByTestId('customer-debt');
    expect(row.textContent).toContain('Owes now');
    expect(row.textContent).toContain('95.00');
    expect(row.textContent).toContain('Credit limit');
    expect(row.textContent).toContain('500.00');
  });

  it('leaves the limit out when the customer has none (NULL means unlimited)', () => {
    view({ paymentMethod: 'credit', selectedCustomer: { loyalty_points: 0, debt_balance: 95, credit_limit: null } });
    expect(screen.getByTestId('customer-debt').textContent).not.toContain('Credit limit');
  });

  it('shows no debt line on a cash sale', () => {
    view({ paymentMethod: 'cash', selectedCustomer: { loyalty_points: 0, debt_balance: 95, credit_limit: 500 } });
    expect(screen.queryByTestId('customer-debt')).toBeNull();
  });

  it('shows the unpaid part as money on the customer account', () => {
    view({ paymentMethod: 'credit', selectedCustomer: customer, underpaid: true, diff: -52, amountDue: 92, amountPaid: '40' });
    expect(screen.getByTestId('credit-note')).toBeInTheDocument();
    expect(screen.getByText(/هيترحّل على حساب العميل|On the customer account/)).toBeInTheDocument();
    expect(screen.getByText(/52\.00/)).toBeInTheDocument();
  });
});
