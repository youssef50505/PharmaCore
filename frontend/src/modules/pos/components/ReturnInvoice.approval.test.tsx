import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnInvoice } from '@/modules/pos/components/ReturnInvoice';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} });
const MED = {
  id: 7, name_en: 'Panadol', name_ar: 'بانادول', strength: '500mg', dosage_form: 'tab', selling_price: 30, strips_per_box: 2, tablets_per_strip: 5,
  batches: [{ id: 11, branch_id: 1, status: 'active', days_left: 100, batch_number: 'OLD', expiry_date: '2027-01-01' }],
};

function setup(returnResponse: () => Promise<Response>) {
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user('pharmacist')));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
    if (url.includes('/api/returns') && init?.method === 'POST') return returnResponse();
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><ReturnInvoice branchId={1} /></AppProvider>);
}

async function submit() {
  fireEvent.change(screen.getByPlaceholderText(/Search by name|ابحث بالاسم/), { target: { value: 'pana' } });
  fireEvent.click(await screen.findByRole('button', { name: /Panadol|بانادول/ }));
  fireEvent.click(screen.getByRole('button', { name: /Confirm return|تأكيد المرتجع/ }));
}

describe('ReturnInvoice above the owner\'s approval limit', () => {
  it('says the return was sent for approval and that no cash has gone back', async () => {
    setup(() => Promise.resolve(json(200, { pending: true, request_id: 4, total: 204, threshold: 200 })));
    await submit();
    await waitFor(() => expect(screen.getByText(/sent to the owner for approval|اتبعت للمالك للموافقة/)).toBeTruthy());
    // the till clears the cart: the return is no longer this screen's to finish
    await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull());
  });
});
