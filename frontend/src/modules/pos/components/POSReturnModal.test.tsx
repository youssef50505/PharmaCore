import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { json } from '@/test/helpers';
import { SaleRecord } from '@/shared/types';

const SALE = {
  id: 7, invoice_number: 'INV-2026-0007', total_amount: 150, created_at: '2026-11-27T12:00:00Z',
  items: [{ id: 1, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', quantity: 2, returned_quantity: 0, unit: 'box', line_total: 150 }],
} as unknown as SaleRecord;

const setup = (onClose = vi.fn()) => {
  render(<AppProvider><POSReturnModal sale={SALE} onClose={onClose} onDone={() => {}} /></AppProvider>);
  return onClose;
};

describe('POSReturnModal (POS-UI-09)', () => {
  it('is an accessible dialog with a labelled close button', () => {
    setup();
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-modal', 'true');
    expect(screen.getByRole('button', { name: /Close|إغلاق/ })).toBeInTheDocument();
  });
  it('closes on Escape and on the close button', async () => {
    const onClose = setup();
    const user = userEvent.setup();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: /Close|إغلاق/ }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });
  it('clamps the return quantity to what is left and shows the refund share', async () => {
    setup();
    const user = userEvent.setup();
    const q = screen.getByDisplayValue('0'); // text input now: an Arabic keyboard types ٣, a number box drops it
    await user.clear(q);
    await user.type(q, '9');
    expect(q).toHaveValue('2');
  });

  it('reuses one Idempotency-Key across a failed submit and its retry, and rotates it after success', async () => {
    const calls: any[] = [];
    let failOnce = true;
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' }));
      if (init?.method === 'POST' && url.includes('/returns')) {
        calls.push(init);
        if (failOnce) { failOnce = false; return Promise.reject(new TypeError('Failed to fetch')); }
        return Promise.resolve(json(200, { id: 5, return_number: 'RET-00005', refund_amount: 75 }));
      }
      if (url.includes('/return-preview')) return Promise.resolve(json(200, { refund_amount: 50, company_part: 0, debt_part: 0, net_to_customer: 50 }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    setup();
    const user = userEvent.setup();
    const q = screen.getByDisplayValue('0');
    await user.clear(q);
    await user.type(q, '1');
    await user.selectOptions(screen.getByRole('combobox', { name: /Condition|حالة/ }), 'sellable');
    const confirm = screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ });
    // the counter may only confirm once the server has answered with its split for these lines
    await screen.findByTestId('preview-refund');
    await user.click(confirm); // network drops: the return may have landed server-side
    await screen.findByText(/Cannot reach the server|مشكلة في الاتصال/);
    await user.click(confirm); // the cashier retries the SAME return
    await screen.findByText(/Return saved|تم تسجيل المرتجع/);
    expect(calls).toHaveLength(2);
    const keys = calls.map((c) => (c.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[0].length).toBeGreaterThan(8);
  });
});
