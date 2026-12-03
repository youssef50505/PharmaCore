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
