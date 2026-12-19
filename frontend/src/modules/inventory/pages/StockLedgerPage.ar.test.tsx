import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { StockLedgerPage } from '@/modules/inventory/pages/StockLedgerPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const row = { medicine_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: '1', opening: 10, received: 20, sold: -8, customer_returned: 0, supplier_returned: 0, counted: 0, adjusted: 0, disposed: 0, transferred_in: 0, transferred_out: 0, other: 0, closing: 22, on_hand_now: 20, difference: -2 };

function setup(rows: unknown[], total = rows.length) {
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    urls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/inventory/stock-ledger')) return Promise.resolve(res(200, { unit: 'tablet', date_from: '2026-11-01', date_to: '2026-11-30', total, rows, totals: { opening: 10, received: 20, sold: -8, closing: 22, on_hand_now: 20 } }));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><StockLedgerPage /></AppProvider>);
  return urls;
}

describe('StockLedgerPage (Arabic)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.restoreAllMocks();
  });

  it('shows the Arabic title, columns, Arabic medicine name and totals row', async () => {
    setup([row]);
    expect(await screen.findByText('كارت الصنف')).toBeInTheDocument();
    expect(await screen.findByText('بنادول')).toBeInTheDocument();
    for (const h of ['الدواء', 'أول المدة (أقراص)', 'آخر المدة (أقراص)', 'الموجود الآن (أقراص)']) expect(screen.getByText(h)).toBeInTheDocument();
    expect(screen.getByText('الإجمالي')).toBeInTheDocument();
  });

  it('flags a shelf mismatch with the Arabic label and explains it', async () => {
    setup([row]);
    await screen.findByText('بنادول');
    const mark = screen.getByRole('img', { name: 'مش مطابق للكارت' });
    expect((mark.getAttribute('title') || '').replace(/[\u061C\u200E\u200F\u2066-\u2069]/g, '')).toBe('فرق -٢');
    expect(screen.getByText(/رصيد الكارت مش مطابق للموجود فعلا دلوقتي/)).toBeInTheDocument();
  });

  it('shows the Arabic empty state', async () => {
    setup([]);
    expect(await screen.findByText('لا توجد حركة مخزون في الفترة دي.')).toBeInTheDocument();
  });

  it('warns in Arabic when the start date is after the end date', async () => {
    setup([row]);
    await screen.findByText('بنادول');
    fireEvent.change(screen.getByLabelText('إلى'), { target: { value: '2000-01-01' } });
    expect(await screen.findByRole('alert')).toHaveTextContent('تاريخ البداية بعد تاريخ النهاية.');
  });

  it('shows the Arabic count and paging buttons', async () => {
    setup([row], 250);
    await screen.findByText('بنادول');
    expect(screen.getByText((_, el) => (el?.textContent || '').replace(/[\u200E\u200F]/g, '') === '٢٥٠ دواء')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'السابق' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'التالي' })).toBeEnabled();
  });
});
