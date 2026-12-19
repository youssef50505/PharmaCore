import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomerAccountModal } from '@/modules/customers/components/CustomerAccountModal';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' };
const customer = {
  id: 42, code: '42', name_en: 'Mona Ali', name_ar: 'منى علي', phone: '01000000042', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 100,
  credit_limit: null, next_refill_date: null, total_orders: 2, total_spent: 250,
};
const statement = {
  customer: { id: 42, name_en: 'Mona Ali', name_ar: 'منى علي', phone: '01000000042' },
  from: null, to: null, opening_balance: 0,
  lines: [{ date: '2026-12-01T10:00:00', type: 'sale', reference: 'INV-1', description: 'Invoice INV-1', description_ar: 'فاتورة INV-1', debit: 100, credit: 0, balance: 100 }],
  closing_balance: 100, current_debt_balance: 100, unreconciled: 0,
};

/** The pharmacist hands the customer a file, not just a screen: the statement downloads as the server's own PDF. */
describe('CustomerAccountModal statement PDF', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
      if (url.includes('/statement.pdf')) return Promise.resolve({
        ok: true, status: 200,
        headers: { get: () => 'attachment; filename="customer-42-statement.pdf"' },
        blob: async () => new Blob([new Uint8Array([37, 80, 68, 70])], { type: 'application/pdf' }),
      } as any);
      if (url.includes('/statement')) return Promise.resolve(json(200, statement));
      return Promise.resolve(json(200, {}));
    }));
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:x'), revokeObjectURL: vi.fn() }));
    HTMLAnchorElement.prototype.click = vi.fn();
  });

  it('tells the pharmacist how long to wait when the export guard refuses (429) instead of failing silently', async () => {
    vi.mocked(fetch).mockImplementation(((url: string) => {
      if (String(url).includes('/api/auth/me')) return Promise.resolve(json(200, me));
      if (String(url).includes('/statement.pdf')) return Promise.resolve({
        ok: false, status: 429,
        headers: { get: (h: string) => (h.toLowerCase() === 'retry-after' ? '60' : null) },
        json: async () => ({ code: 'export_rate_limited', detail: 'Too many exports in a short time. Please wait and try again.' }),
      } as any);
      if (String(url).includes('/statement')) return Promise.resolve(json(200, statement));
      return Promise.resolve(json(200, {}));
    }) as any);
    render(<AppProvider><CustomerAccountModal customer={customer as any} onClose={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('print-statement')).toBeEnabled());
    await userEvent.click(screen.getByTestId('print-statement'));
    await userEvent.click(await screen.findByTestId('download-statement-pdf'));
    expect(await screen.findByText('طلبات التصدير كتير في وقت قصير. استنى 60 ثانية وحاول تاني.')).toBeInTheDocument();
  });

  it('offers the PDF beside print and asks the server for it', async () => {
    render(<AppProvider><CustomerAccountModal customer={customer as any} onClose={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('print-statement')).toBeEnabled());
    await userEvent.click(screen.getByTestId('print-statement'));
    const dl = await screen.findByTestId('download-statement-pdf');
    await userEvent.click(dl);
    await waitFor(() => {
      const called = vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('/api/customers/42/statement.pdf'));
      expect(called).toBe(true);
    });
  });
});
