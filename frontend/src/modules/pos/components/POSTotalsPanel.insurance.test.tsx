import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsCards } from '@/modules/pos/components/POSTotalsPanel';

const base = {
  cap: 10, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: null, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 34, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 68, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};

/** formatPct/formatEGP wrap their digits in bidi isolates; the words around them are what the cashier reads. */
const plain = (s: string | null) => (s ?? '').replace(/[\u2066-\u2069\u200E\u200F]/g, '');

// The panel is split on main: the cards carry the totals (and this cover row), the tender bar carries the amount
// the cashier types. The assertions below are about the totals card, so they render that half.
const view = (over = {}) => render(<AppProvider><POSTotalsCards {...({ ...base, ...over } as any)} /></AppProvider>);

// #1503: the net the cashier quotes is the customer's share, and the panel has to name the cover that took the rest.
describe('insurance cover at the till (#1503)', () => {
  beforeEach(() => localStorage.clear());

  it('names the cover on the net row itself, with no row of its own', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view({ insurance: { label: 'QC Insurance', pct: 50, share: 34 } });
    const note = screen.getByTestId('pos-insurance-note');
    expect(plain(note.textContent)).toBe('· Covered by QC Insurance (50%)');
    expect(screen.queryByTestId('pos-insurance-row')).toBeNull();
    // the cover note is inside the net row: one figure, one label, nothing extra between them
    expect(screen.getByTestId('pos-net-row').contains(note)).toBe(true);
    expect(plain(screen.getByTestId('pos-net-row').lastElementChild?.textContent)).toBe('EGP 34.00');
  });

  it('says the net is the customer share once a cover applies', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view({ insurance: { label: 'QC Insurance', pct: 50, share: 34 } });
    expect(screen.getByText('Customer pays')).toBeInTheDocument();
    expect(screen.queryByText('Net')).toBeNull();
  });

  it('shows the cover in Arabic, with no Latin text and no raw number label', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view({ insurance: { label: 'تأمين كيو سي', pct: 50, share: 34 } });
    const text = plain(screen.getByTestId('pos-insurance-note').textContent);
    expect(text).toContain('تغطية تأمين كيو سي');
    expect(text).toContain('٪');
    expect(text).not.toMatch(/[A-Za-z]/);
    expect(plain(screen.getByText('الإجمالي المستحق').textContent)).toBe('الإجمالي المستحق');
  });

  it('keeps the plain net when no policy is picked', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view({ amountDue: 68, insurance: null });
    expect(screen.queryByTestId('pos-insurance-note')).toBeNull();
    expect(screen.getByText('Net')).toBeInTheDocument();
  });

  it('hides the cover row when the policy covers nothing', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view({ insurance: null });
    expect(screen.queryByTestId('pos-insurance-note')).toBeNull();
  });
});
