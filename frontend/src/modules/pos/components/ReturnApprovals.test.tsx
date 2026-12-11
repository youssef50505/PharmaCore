import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnApprovals } from '@/modules/pos/components/ReturnApprovals';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} });
const PENDING = {
  id: 4, branch_id: 1, status: 'pending', refund_method: 'cash', reason: 'changed mind', total: 204,
  lines: [{ medicine_id: 7, quantity: 3, unit: 'box' }],
  requested_by: { id: 2, en: 'Dr. Omar', ar: 'د. عمر' }, decided_by: null, decision_note: '',
  decided_at: null, sale_return_id: null, created_at: '2026-12-05T12:00:00',
};

function setup(role: string, rows: any[]) {
  const calls: { url: string; method: string }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user(role)));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/return-approval-requests')) {
      calls.push({ url, method: init?.method || 'GET' });
      if (init?.method === 'POST') return Promise.resolve(json(200, { id: 4, status: 'approved' }));
      return Promise.resolve(json(200, rows));
    }
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ReturnApprovals /></AppProvider>);
  return calls;
}

describe('ReturnApprovals', () => {
  it('names the invoice a held return is on, so the owner can judge it', async () => {
    setup('admin', [{ ...PENDING, sale_id: 9, invoice_number: 'INV-2026-1070' }]);
    expect(await screen.findByText(/INV-2026-1070/)).toBeTruthy();
  });

  it('the owner sees a pending return and approves it on the right endpoint', async () => {
    const calls = setup('admin', [PENDING]);
    fireEvent.click(await screen.findByRole('button', { name: /Approve|موافقة/ }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.includes('/api/return-approval-requests/4/approve'))).toBe(true));
  });

  it('a pharmacist sees the return waiting but gets no approve button', async () => {
    setup('pharmacist', [PENDING]);
    expect(await screen.findByText(/Dr. Omar|د. عمر/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Approve|موافقة/ })).toBeNull();
    expect(screen.getByText(/Waiting for the owner|مستني المالك/)).toBeTruthy();
  });


  it('shows the owner the value, the cash and the debt he is signing', async () => {
    setup('admin', [{ ...PENDING, total: 68, refund_value: 268, cash_out: 68, debt_cancelled: 200 }]);
    expect(await screen.findByText(/268/)).toBeTruthy();
    expect(screen.getByText(/cash out|كاش من الدرج/)).toBeTruthy();
    expect(screen.getByText(/debt cancelled|دين بيتلغي/)).toBeTruthy();
  });

  it('a row written before the change has no value or cash figure, and still prints its own amount', async () => {
    // Rows that were requested under the old rule keep NULL in both columns (migration 0100). The panel must read
    // them with the figure they were signed with, and must not claim a debt that nobody recorded.
    setup('admin', [{ ...PENDING }]);
    const amounts = await screen.findAllByText(/204/);
    expect(amounts.length).toBeGreaterThan(0);
    expect(screen.queryByText(/debt cancelled|دين بيتلغي/)).toBeNull();
  });

  it('renders nothing when there is nothing waiting', async () => {
    setup('admin', []);
    await waitFor(() => expect(screen.queryByTestId('return-approvals')).toBeNull());
  });
});
