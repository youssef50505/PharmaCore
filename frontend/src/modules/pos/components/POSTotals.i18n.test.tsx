import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSTotalsPanel } from '@/modules/pos/components/POSTotalsPanel';

const base = {
  cap: 10, invoiceDiscount: 0, setInvoiceDiscount: vi.fn(), overCap: false, overSubtotal: false, discountPct: 0,
  selectedCustomer: { id: 1, loyalty_points: 1250 }, redeemPoints: 0, setRedeemPoints: vi.fn(), paymentMethod: 'cash' as const, setPaymentMethod: vi.fn(),
  amountPaid: '', setAmountPaid: vi.fn(), paidRef: React.createRef<HTMLInputElement>(), hasCart: true, amountDue: 100, changeDue: 0,
  underpaid: false, diff: 0, grossSubtotal: 100, lineDiscounts: 0, loyaltyDiscount: 0, walletFee: 0, blocked: false, submitting: false,
  onComplete: vi.fn(),
};
const view = () => render(<AppProvider><POSTotalsPanel {...(base as any)} /></AppProvider>);

describe('POSTotalsPanel i18n (TC-POS-I18N-07..08)', () => {
  beforeEach(() => localStorage.clear());
  it('TC-POS-I18N-07: Arabic shows loyalty points, tax percent and currency label in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view();
    expect(screen.getByText(/نقاط الولاء/).textContent).toContain('١٬٢٥٠');
    expect(screen.getByText(/الضريبة/).textContent).toContain('٠٪');
    expect(screen.getByText(/الحد الأقصى/).textContent).toContain('ج.م');
    expect(screen.getByText(/الحد الأقصى/).textContent).not.toContain('EGP');
  });
  it('TC-POS-I18N-08: English keeps Latin digits, 0% and EGP', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view();
    expect(screen.getByText(/Loyalty/).textContent).toContain('1250 pts');
    expect(screen.getByText(/Tax/).textContent).toContain('0%');
    expect(screen.getByText(/max/).textContent).toContain('EGP');
  });
});
