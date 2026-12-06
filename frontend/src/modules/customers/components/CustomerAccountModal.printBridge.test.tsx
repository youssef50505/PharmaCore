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
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 180,
  credit_limit: null, next_refill_date: null, total_orders: 2, total_spent: 250,
};

/** An old customer: the shop carried a balance for her from before it recorded movements, then sold her 100 on
 *  credit. The movements add up to 100; she actually owes 180. */
const statement = {
  customer: { id: 42, name_en: 'Mona Ali', name_ar: 'منى علي', phone: '01000000042' },
  from: null, to: null, opening_balance: 0,
  lines: [{ date: '2026-12-01T10:00:00', type: 'sale', reference: 'INV-1', description: 'Credit sale INV-1', description_ar: 'بيع آجل INV-1', debit: 100, credit: 0, balance: 100 }],
  closing_balance: 100, current_debt_balance: 180, unreconciled: 80,
};

describe('CustomerAccountModal printed statement: it closes on the money the pharmacist collects', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
      if (url.includes('/statement')) return Promise.resolve(json(200, statement));
      return Promise.resolve(json(200, {}));
    }));
  });

  it('prints 180 as the closing balance, with a bridge row for the 80 the movements do not explain', async () => {
    render(<AppProvider><CustomerAccountModal customer={customer as any} onClose={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('print-statement')).toBeEnabled());
    await userEvent.click(screen.getByTestId('print-statement'));

    const paper = await screen.findByTestId('statement-print');
    // the paper used to end on 100 - the sum of the movements - for a customer who owes 180
    expect(screen.getByTestId('print-closing').textContent).toContain('180');
    expect(screen.getByTestId('print-closing').textContent).not.toContain('100.00');
    const bridge = screen.getByTestId('print-bridge');
    expect(bridge.textContent).toContain('80');
    expect(paper.textContent).not.toContain('Closing balance100');
  });
});
