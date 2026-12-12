import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RecallsPage } from '@/modules/inventory/pages/RecallsPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const HEAD = { id: 4, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'LOT9', reason: 'Supplier notice', status: 'open', close_action: null, units_quarantined: 12, created_at: '2026-11-30T10:00:00', closed_at: null };
const DETAIL = { ...HEAD, batches: [{ batch_id: 1, branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity_at_recall: 12, quantity_now: 12, batch_status: 'recalled' }], sold_from_lot: [{ sale_id: 7, invoice_number: 'INV-7', status: 'completed', sold_at: '2026-11-29T09:00:00', quantity: 2, unit: 'box', customer_name: 'منى', customer_phone: '0100' }] };

function stub(list: unknown[] = [HEAD], detail: unknown = DETAIL) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (/\/api\/recalls\/\d+\/close/.test(url)) return Promise.resolve(res(200, { ...(detail as object), status: 'closed' }));
    if (/\/api\/recalls\/\d+/.test(url)) return Promise.resolve(res(200, detail));
    if (url.includes('/api/recalls') && init?.method === 'POST') return Promise.resolve(res(200, HEAD));
    if (url.includes('/api/recalls')) return Promise.resolve(res(200, list));
    if (url.includes('/api/medicines')) return Promise.resolve(res(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول' }]));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><RecallsPage /></AppProvider>);
  return calls;
}

describe('RecallsPage (Arabic)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.restoreAllMocks();
  });

  it('shows Arabic medicine and branch names, column headings and the sold-invoice list in the details', async () => {
    stub();
    await screen.findByText('LOT9');
    expect(screen.getAllByText('بنادول').length).toBeGreaterThan(1);
    for (const h of ['التشغيلة', 'وحدات محجوزة', 'السبب', 'تاريخ الفتح']) expect(screen.getAllByText(h).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole('button', { name: 'التفاصيل' }));
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'تفاصيل السحب' })).toBeInTheDocument();
    expect(screen.getByText('المعادي')).toBeInTheDocument();
    expect(screen.getByText('منى')).toBeInTheDocument();
    expect(screen.getByText(/اتباع من التشغيلة دي/)).toBeInTheDocument();
  });

  it('asks the Arabic confirm question before closing with release and sends the release action', async () => {
    const calls = stub();
    await screen.findByText('LOT9');
    await userEvent.click(screen.getByRole('button', { name: 'التفاصيل' }));
    await screen.findByText('INV-7');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'ترجيع للبيع' }));
    expect(confirm).toHaveBeenCalledWith('ترجيع الوحدات المحجوزة للبيع؟');
    await waitFor(() => expect(calls.some((x) => x.url.includes('/close'))).toBe(true));
    expect(JSON.parse(calls.find((x) => x.url.includes('/close'))!.init.body)).toEqual({ action: 'release' });
    expect(await screen.findByText('تم إغلاق السحب')).toBeInTheDocument();
  });

  it('keeps the units and sends nothing when the Arabic keep confirm is declined', async () => {
    const calls = stub();
    await screen.findByText('LOT9');
    await userEvent.click(screen.getByRole('button', { name: 'التفاصيل' }));
    await screen.findByText('INV-7');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'إبقاء في الحجر وإغلاق' }));
    expect(confirm).toHaveBeenCalledWith('إبقاء الوحدات في الحجر للإرجاع أو الإتلاف وإغلاق السحب؟');
    expect(calls.some((x) => x.url.includes('/close'))).toBe(false);
  });

  it('rejects an empty form in Arabic and confirms the recall of a lot in Arabic', async () => {
    const calls = stub();
    await screen.findByText('LOT9');
    const form = screen.getByRole('button', { name: 'سحب التشغيلة' }).closest('form')!;
    fireEvent.submit(form);
    expect(await screen.findByText('اختار الدواء واكتب رقم التشغيلة.')).toBeInTheDocument();
    expect(calls.some((x) => x.init?.method === 'POST')).toBe(false);
    await screen.findByRole('option', { name: 'بنادول' });
    await userEvent.selectOptions(screen.getByLabelText('الدواء'), '3');
    fireEvent.change(screen.getByLabelText('رقم التشغيلة'), { target: { value: 'LOT9' } });
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.submit(form);
    expect(confirm).toHaveBeenCalledWith('سحب التشغيلة \u2066LOT9\u2069؟ هتتوقف عن البيع في كل الفروع فورا.');
    await waitFor(() => expect(calls.some((x) => x.init?.method === 'POST')).toBe(true));
  });

  it('shows the Arabic empty states for open and closed recalls', async () => {
    stub([]);
    expect(await screen.findByText('لا توجد سحوبات مفتوحة.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'مغلقة' }));
    expect(await screen.findByText('لا توجد سحوبات مغلقة.')).toBeInTheDocument();
  });
});
