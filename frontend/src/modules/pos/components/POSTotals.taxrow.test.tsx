import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';

const base = {
  cap: 10, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: null, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 114, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 100, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};

describe('POSTotalsPanel tax row (critic D43)', () => {
  beforeEach(() => localStorage.clear());
  it('with a 14% shop tax the totals show one tax row at 14%, not a 0% row beside it', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><POSTotalsPanel {...({ ...base, taxAmount: 14, taxRatePct: 14 } as any)} /></AppProvider>);
    const rows = screen.getAllByText(/^Tax/);
    expect(rows.map((r) => r.textContent)).toEqual(['Tax (14%)']);
  });
});
