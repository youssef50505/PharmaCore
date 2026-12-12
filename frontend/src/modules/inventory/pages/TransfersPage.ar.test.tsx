import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { TransfersPage } from '@/modules/inventory/pages/TransfersPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const BR = [1, 2].map((id) => ({ id, name_en: id === 1 ? 'Maadi' : 'Nasr', name_ar: id === 1 ? 'المعادي' : 'نصر', code: `B${id}`, address: '', phone: '', manager_name: '', is_main: id === 1, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 }));
const T = { id: 9, transfer_number: 'TR-9', status: 'in_transit', from_branch_id: 1, from_branch_en: 'Maadi', from_branch_ar: 'المعادي', to_branch_id: 2, to_branch_en: 'Nasr', to_branch_ar: 'نصر', medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', quantity: 5, notes: '', created_at: '2026-11-30T10:00:00', closed_at: null, batches: [] };

function setup(transit: unknown[] = [T]) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/branches')) return Promise.resolve(res(200, BR));
    if (url.includes('/api/transfers/in-transit')) return Promise.resolve(res(200, transit));
    if (url.includes('/api/transfers/ship')) return Promise.resolve(res(200, { transfer_number: 'TR-10' }));
    if (url.includes('/api/transfers/')) return Promise.resolve(res(200, { id: 9, status: 'received' }));
    if (url.includes('/api/medicines')) return Promise.resolve(res(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول', barcode: '1' }]));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><TransfersPage /></AppProvider>);
  return calls;
}

describe('TransfersPage (Arabic)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.restoreAllMocks();
  });

  it('shows the Arabic title, columns, branch and medicine names', async () => {
    setup();
    expect(await screen.findByText('تحويلات المخزون في الطريق')).toBeInTheDocument();
    await screen.findByText('TR-9');
    for (const h of ['الرقم', 'الكمية', 'من', 'إلى', 'تاريخ الشحن']) expect(screen.getAllByText(h).length).toBeGreaterThan(0);
    expect(screen.getAllByText('بنادول').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'تأكيد الاستلام' })).toBeInTheDocument();
  });

  it('confirms receipt from the Arabic button', async () => {
    const calls = setup();
    await screen.findByText('TR-9');
    await userEvent.click(screen.getByRole('button', { name: 'تأكيد الاستلام' }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/transfers/9/receive') && c.init?.method === 'POST')).toBe(true));
    expect(await screen.findByText('تم استلام TR-9')).toBeInTheDocument();
  });

  it('asks the Arabic cancel question naming the sending branch and sends nothing when declined', async () => {
    const calls = setup();
    await screen.findByText('TR-9');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'إلغاء' }));
    expect(confirm).toHaveBeenCalledWith('إلغاء TR-9؟ المخزون هيرجع لفرع المعادي.');
    expect(calls.some((c) => c.url.includes('/cancel'))).toBe(false);
  });

  it('rejects a ship request with no medicine in Arabic', async () => {
    const calls = setup();
    await screen.findByText('TR-9');
    const form = screen.getByRole('button', { name: 'شحن المخزون' }).closest('form')!;
    fireEvent.submit(form);
    expect(await screen.findByText('اختار الدواء.')).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('/api/transfers/ship'))).toBe(false);
  });

  it('shows the Arabic empty state', async () => {
    setup([]);
    expect(await screen.findByText('لا توجد تحويلات في الطريق.')).toBeInTheDocument();
  });
});
