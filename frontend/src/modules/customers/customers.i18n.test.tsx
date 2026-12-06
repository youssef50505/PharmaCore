import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { CustomerAccountModal } from '@/modules/customers/components/CustomerAccountModal';
import { PoliciesModal } from '@/modules/customers/components/PoliciesModal';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 2, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const CUSTOMER = {
  id: 4, code: '4', name_en: 'Mona', name_ar: 'منى', phone: '01001234567', email: 'N/A', address: 'شارع 1',
  allergies: 'N/A', chronic_conditions: 'N/A', notes: 'N/A', loyalty_points: 1250, debt_balance: 250,
  next_refill_date: '2026-12-05', total_orders: 12, total_spent: 1500.5,
};
const STATEMENT = {
  opening_balance: 0,
  lines: [
    { date: '2026-11-10T10:00:00', type: 'sale', reference: 'INV-3', description: '', debit: 300, credit: 0, balance: 300 },
    { date: '2026-11-12T10:00:00', type: 'payment', reference: 'PAY-1', description: '', debit: 0, credit: 100, balance: 200 },
  ],
  closing_balance: 200, current_debt_balance: 250, unreconciled: 0,
};
const POLICY = {
  id: 7, customer_id: 4, company_id: 1, company_name_en: 'MedLife', company_name_ar: 'ميدلايف', member_no: 'M-1',
  coverage_pct: 80, per_invoice_limit: 500, valid_from: '2026-01-01', valid_to: '2026-12-31', is_active: true,
};
const COMPANIES = [{ id: 1, name_en: 'MedLife', name_ar: 'ميدلايف', default_coverage_pct: 70, is_active: true }];

function stubFetch(routes: Record<string, unknown>) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    const hit = Object.keys(routes).sort((a, b) => b.length - a.length).find((k) => url.includes(k));
    return Promise.resolve(json(200, hit ? routes[hit] : []));
  }));
}

const lang = (l: 'ar' | 'en') => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', l); };

describe('Customers page i18n (TC-CUST-I18N)', () => {
  beforeEach(() => { vi.restoreAllMocks(); lang('ar'); });

  it('TC-CUST-I18N-01: the statement dates follow the UI language', async () => {
    stubFetch({ '/statement': STATEMENT });
    const { unmount } = render(<AppProvider><CustomerAccountModal customer={{ id: 4, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
    expect((await screen.findByText('INV-3')).closest('tr')!.textContent).toContain('٢٠٢٦');
    unmount();
    lang('en');
    render(<AppProvider><CustomerAccountModal customer={{ id: 4, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
    expect((await screen.findByText('INV-3')).closest('tr')!.textContent).toContain('10/11/2026');
  });

  it('TC-CUST-I18N-02: the add-customer placeholders are English in the English UI', async () => {
    lang('en');
    stubFetch({ '/api/customers': [CUSTOMER] });
    render(<AppProvider><CustomersPage /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: /Add Customer/ }));
    expect(screen.getByPlaceholderText('Customer name (Arabic or English) *')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Full address (street, area, city) *')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/العنوان بالتفصيل/);
  });

  it('TC-CUST-I18N-03: counts, the refill date and the payment method are localized', async () => {
    stubFetch({ '/api/customers': [CUSTOMER], '/customers/4/purchases': [{ id: 1, invoice_number: 'INV-9', total_amount: 90, payment_method: 'cash', status: 'completed', created_at: '2026-11-20T09:00:00', items: [{ name_en: 'P', name_ar: 'ب', quantity: 3, line_total: 90 }] }] });
    render(<AppProvider><CustomersPage /></AppProvider>);
    const card = (await screen.findByText('منى')).closest('div.bg-white')!;
    expect(card.textContent).toContain('١٬٢٥٠');
    expect(card.textContent).toContain('١٢');
    expect(card.textContent).toContain('٠٥‏/١٢‏/٢٠٢٦');
    await userEvent.click(screen.getByRole('button', { name: 'المشتريات' }));
    expect(await screen.findByText('INV-9')).toBeInTheDocument();
    // the method comes from the one shared label table (shared/lib/paymentMethodLabels), the same one the slip and
    // the exported sheets read: an Arabic page says نقدي, never the stored key
    expect(screen.getByText(/نقدي/)).toBeInTheDocument();
    expect(document.body.textContent).not.toContain('CASH');
    expect(document.body.textContent).not.toContain('cash');
  });

  it('TC-CUST-I18N-04: the insurance table shows the coverage percent and dates in Arabic digits', async () => {
    stubFetch({ '/policies': [POLICY], '/api/insurance/companies': COMPANIES });
    render(<AppProvider><PoliciesModal customer={{ id: 4, name_en: 'Mona' }} onClose={() => {}} /></AppProvider>);
    expect(await screen.findByText('M-1')).toBeInTheDocument();
    const row = screen.getByText('M-1').closest('tr')!;
    expect(row.textContent).toContain('٨٠');
    expect(row.textContent).toContain('٢٠٢٦');
  });
});
