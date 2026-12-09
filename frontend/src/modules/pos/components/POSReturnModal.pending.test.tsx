import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReturnModal } from '@/modules/pos/components/POSReturnModal';
import { json } from '@/test/helpers';
import { SaleRecord } from '@/shared/types';

// A return against an invoice above the owner's limit comes back as a pending request, not a saved return (#1496).
const SALE = {
  id: 11, invoice_number: 'INV-2026-0011', total_amount: 500, created_at: '2026-12-05T09:00:00Z',
  items: [{
    id: 4, medicine_id: 10, medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا',
    batch_number: 'B1', quantity: 1, unit: 'box', unit_price: 500, unit_cost: 300, line_total: 500,
    returned_quantity: 0, returned_tablets: 0, line_tablets: 30, tablets_per_box: 30, tablets_per_strip: 10,
  }],
} as unknown as SaleRecord;

describe('POSReturnModal above the owner\'s approval limit', () => {
  it('says the return went to the owner, never that it was saved, and hands no voucher to the till', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: '' }));
      if (init?.method === 'POST' && url.includes('/returns')) return Promise.resolve(json(200, { pending: true, request_id: 4, total: 500, threshold: 100 }));
      if (url.includes('/return-preview')) return Promise.resolve(json(200, { refund_amount: 500, company_part: 0, debt_part: 0, net_to_customer: 500 }));
      return Promise.resolve(json(200, []));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    const onDone = vi.fn();
    const onClose = vi.fn();
    render(<AppProvider><POSReturnModal sale={SALE} onClose={onClose} onDone={onDone} /></AppProvider>);
    const user = userEvent.setup();
    const q = screen.getByRole('textbox', { name: /Return quantity|كمية المرتجع/ });
    await user.clear(q);
    await user.type(q, '1');
    await user.selectOptions(screen.getByRole('combobox', { name: /Condition|حالة/ }), 'sellable');
    expect(await screen.findByTestId('preview-refund')).toHaveTextContent('500.00');
    await user.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
    await waitFor(() => expect(screen.getByText(/sent to the owner for approval|اتبعت للمالك للموافقة/)).toBeTruthy());
    expect(screen.queryByText(/Return saved and stock restored|تم تسجيل المرتجع/)).toBeNull();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(onDone).toHaveBeenCalledWith(); // a refresh, with no saved return to print
  });
});
