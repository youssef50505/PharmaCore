import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';
import { largestLegMethod, legsPayload, legsTotal } from '@/modules/pos/components/POSSplitPayments';

const base = {
  cap: 10, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: null, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 100, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 100, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};
const view = (over = {}) => render(<AppProvider><POSTotalsPanel {...base} {...over} /></AppProvider>);

describe('split payment helpers', () => {
  it('sums legs to the piaster, sends only legs with an amount, and names the largest leg', () => {
    const legs = [{ method: 'cash' as const, amount: '60.10' }, { method: 'card' as const, amount: '39.9' }, { method: 'wallet' as const, amount: '' }];
    expect(legsTotal(legs)).toBe(100);
    expect(legsPayload(legs)).toEqual([{ method: 'cash', amount: 60.1 }, { method: 'card', amount: 39.9 }]);
    expect(largestLegMethod(legs)).toBe('cash');
  });

  it('reads Arabic-Indic digits and the Arabic decimal separator in a leg', () => {
    const legs = [{ method: 'cash' as const, amount: '٦٠٫٥' }, { method: 'card' as const, amount: '40' }];
    expect(legsTotal(legs)).toBe(100.5);
    expect(legsPayload(legs)).toEqual([{ method: 'cash', amount: 60.5 }, { method: 'card', amount: 40 }]);
  });

  it('rounds each leg to the piaster like the server, so the sent sum matches the shown sum', () => {
    const legs = [{ method: 'cash' as const, amount: '10.555' }, { method: 'card' as const, amount: '10.555' }];
    const payload = legsPayload(legs);
    expect(payload).toEqual([{ method: 'cash', amount: 10.56 }, { method: 'card', amount: 10.56 }]);
    expect(payload.reduce((a, l) => a + l.amount, 0)).toBeCloseTo(legsTotal(legs), 2);
  });
});

describe('POSTotalsPanel split payment', () => {
  beforeEach(() => localStorage.setItem('pharmacore_lang', 'en'));

  it('offers split payment and starts it with two legs, the current method first', () => {
    const setLegs = vi.fn();
    view({ setLegs, legs: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Split payment' }));
    expect(setLegs).toHaveBeenCalledWith([{ method: 'cash', amount: '' }, { method: 'card', amount: '' }]);
  });

  it('shows the legs, hides the single amount field and edits a leg', () => {
    const setLegs = vi.fn();
    const legs = [{ method: 'cash' as const, amount: '60' }, { method: 'card' as const, amount: '' }];
    view({ setLegs, legs });
    expect(document.getElementById('pos-amount-paid')).toBeNull();
    fireEvent.change(screen.getByLabelText('Payment 2 amount'), { target: { value: '40' } });
    expect(setLegs).toHaveBeenCalledWith([legs[0], { method: 'card', amount: '40' }]);
    fireEvent.click(screen.getByRole('button', { name: 'Put the rest on the last payment' }));
    expect(setLegs).toHaveBeenLastCalledWith([legs[0], { method: 'card', amount: '40' }]);
  });

  it('removing a leg from a two-leg split leaves split mode; from three it drops just that leg', () => {
    const setLegs = vi.fn();
    const two = [{ method: 'cash' as const, amount: '60' }, { method: 'card' as const, amount: '40' }];
    const { unmount } = view({ setLegs, legs: two });
    fireEvent.click(screen.getByRole('button', { name: 'Remove payment 2' }));
    expect(setLegs).toHaveBeenLastCalledWith([]);
    unmount();
    const three = [...two, { method: 'wallet' as const, amount: '5' }];
    view({ setLegs, legs: three });
    fireEvent.click(screen.getByRole('button', { name: 'Remove payment 1' }));
    expect(setLegs).toHaveBeenLastCalledWith([three[1], three[2]]);
  });
});
