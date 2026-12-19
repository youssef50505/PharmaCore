import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSSalesHistoryTable } from '@/modules/pos/components/POSSalesHistoryTable';
import { SaleRecord } from '@/shared/types';

const sale = (o: Record<string, unknown>) => ({
  id: 1, invoice_number: 'INV-1', total_amount: 10, payment_method: 'cash', status: 'completed', created_at: '2026-11-27T12:00:00Z', items: [], ...o,
}) as unknown as SaleRecord;

const view = (sales: SaleRecord[]) =>
  render(<AppProvider><POSSalesHistoryTable sales={sales} onViewReceipt={() => {}} onReturn={() => {}} /></AppProvider>);

afterEach(() => localStorage.clear());

// POS-UI-10: the customer column follows the interface language (it used to always show the English name)
describe('POSSalesHistoryTable customer column', () => {
  it('shows the Arabic customer name in Arabic', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view([sale({ customer_name_en: 'Walk-in Customer', customer_name_ar: 'عميل نقدي' })]);
    expect(screen.getByText('عميل نقدي')).toBeInTheDocument();
    expect(screen.queryByText('Walk-in Customer')).not.toBeInTheDocument();
  });
  it('shows the English customer name in English', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view([sale({ customer_name_en: 'Walk-in Customer', customer_name_ar: 'عميل نقدي' })]);
    expect(screen.getByText('Walk-in Customer')).toBeInTheDocument();
  });
  it('a typed walk-in name wins in both languages', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view([sale({ customer_name: 'أحمد', customer_name_en: 'Walk-in Customer', customer_name_ar: 'عميل نقدي' })]);
    expect(screen.getByText('أحمد')).toBeInTheDocument();
  });
});

// D44: a fully insurer-billed sale is stored with payment_method "insurance"; the history showed that raw code
describe('POSSalesHistoryTable payment column', () => {
  it('labels an insurance sale in Arabic, not the raw code', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view([sale({ payment_method: 'insurance' })]);
    expect(screen.queryByText('insurance')).not.toBeInTheDocument();
    expect(screen.getByText('تأمين')).toBeInTheDocument();
  });
  it('labels an insurance sale in English', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view([sale({ payment_method: 'insurance' })]);
    expect(screen.getByText('Insurance')).toBeInTheDocument();
  });
});

// #2393: a returned invoice read "completed" in the history with no amount. The row now says how much came back.
describe('POSSalesHistoryTable refund column', () => {
  // the issue's own measurement: INV-2026-1065, 400.00 paid, a full return that posted 68.00
  const issueSale = (o: Record<string, unknown> = {}) => sale({
    invoice_number: 'INV-2026-1065', total_amount: 400, amount_paid: 400,
    refund: { state: 'full', count: 1, amount: 68 }, ...o,
  });

  it('says a fully returned invoice is refunded, and shows the money that came back', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view([issueSale()]);
    expect(screen.queryByText('مكتملة')).not.toBeInTheDocument();
    expect(screen.getByTestId('sale-status')).toHaveTextContent('مرتجع كامل');
    // the amount and what the customer paid, in one look: 68 back out of 400, not a wrong number on a 400 invoice
    expect(screen.getByTestId('refund-amount')).toHaveTextContent(/٦٨٫٠٠/);
    expect(screen.getByTestId('refund-amount')).toHaveTextContent(/٤٠٠٫٠٠/);
  });
  it('says the same in English', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view([issueSale()]);
    expect(screen.getByTestId('sale-status')).toHaveTextContent('Fully refunded');
    expect(screen.getByTestId('refund-amount')).toHaveTextContent('Refund EGP 68.00 of EGP 400.00');
  });
  it('marks a partly returned invoice as partial, with the part that came back', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view([issueSale({ refund: { state: 'partial', count: 2, amount: 40 } })]);
    expect(screen.getByTestId('sale-status')).toHaveTextContent('Partially refunded');
    expect(screen.getByTestId('refund-amount')).toHaveTextContent('40.00');
  });
  it('never says a refund came out of a payment it went over, and names the gap instead', () => {
    // refund 68.00 on an invoice whose customer paid 46.00: printing "68.00 of 46.00" reads as a broken record
    localStorage.setItem('pharmacore_lang', 'en');
    view([issueSale({ total_amount: 46, amount_paid: 46, refund: { state: 'full', count: 1, amount: 68 } })]);
    const line = screen.getByTestId('refund-amount');
    expect(line).toHaveTextContent('Refund EGP 68.00');
    expect(line).toHaveTextContent('more than the EGP 46.00');
    expect(line).not.toHaveTextContent(' of ');
    expect(line.querySelector('svg')).not.toBeNull(); // the warning marker, not only the words
  });
  it('keeps the "of" wording in Arabic for a refund that fits inside the payment', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    view([issueSale()]);
    expect(screen.getByTestId('refund-amount')).toHaveTextContent(/مرتجع/);
    expect(screen.getByTestId('refund-amount')).toHaveTextContent(/من/);
    expect(screen.getByTestId('refund-amount').querySelector('svg')).toBeNull();
  });
  it('leaves an invoice with no return reading completed, with no refund line', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    view([sale({ refund: { state: 'none', count: 0, amount: 0 } })]);
    expect(screen.getByTestId('sale-status')).toHaveTextContent('Completed');
    expect(screen.queryByTestId('refund-amount')).not.toBeInTheDocument();
  });
});
