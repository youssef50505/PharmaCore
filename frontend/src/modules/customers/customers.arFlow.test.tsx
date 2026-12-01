import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'admin', branch_id: 2, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const CUSTOMER = {
  id: 4, code: '4', name_en: 'Mona', name_ar: 'منى', phone: '01001234567', email: 'N/A', address: '',
  allergies: 'N/A', chronic_conditions: 'N/A', notes: 'N/A', loyalty_points: 1250, debt_balance: 250,
  next_refill_date: null, total_orders: 12, total_spent: 1500.5,
};

let writes: { url: string; method: string; body: any }[];
function mount() {
  writes = [];
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (method !== 'GET') { writes.push({ url, method, body: o?.body ? JSON.parse(String(o.body)) : null }); return Promise.resolve(json(200, CUSTOMER)); }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [CUSTOMER]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
}

describe('CustomersPage Arabic flows', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('shows the Arabic search box, add button, card wording and the missing-address warning', async () => {
    mount();
    expect(await screen.findByText('Mona')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('بحث بكود العميل أو الاسم أو التليفون أو العنوان...')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /عميل جديد/ })).toBeInTheDocument();
    expect(screen.getByText('لا يوجد عنوان، من فضلك أضفه')).toBeInTheDocument();
    expect(screen.getByText(/نقطة/)).toBeInTheDocument();
    expect(screen.getByText(/فاتورة/)).toBeInTheDocument();
    expect(screen.getByText(/مديونية:/)).toBeInTheDocument();
    for (const b of ['المشتريات', 'الحساب']) expect(screen.getByRole('button', { name: new RegExp(b) })).toBeInTheDocument();
  });

  it('opens the add form with Arabic placeholders and buttons', async () => {
    mount();
    await screen.findByText('Mona');
    await userEvent.click(screen.getByRole('button', { name: /عميل جديد/ }));
    expect(await screen.findByText('إضافة عميل / مريض')).toBeInTheDocument();
    for (const p of ['اسم العميل (بالعربي) *', 'رقم الموبايل *', 'العنوان بالتفصيل (الشارع، المنطقة، المدينة) *', 'البريد الإلكتروني', 'الحساسية (مثال: بنسلين)', 'الأمراض المزمنة']) {
      expect(screen.getByPlaceholderText(p)).toBeInTheDocument();
    }
    expect(screen.getByRole('button', { name: 'حفظ العميل' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'إلغاء' })).toBeInTheDocument();
  });

  it('saves a new customer from the Arabic form and confirms in Arabic', async () => {
    mount();
    await screen.findByText('Mona');
    await userEvent.click(screen.getByRole('button', { name: /عميل جديد/ }));
    fireEvent.change(await screen.findByPlaceholderText('اسم العميل (بالعربي) *'), { target: { value: 'سارة' } });
    fireEvent.change(screen.getByPlaceholderText('رقم الموبايل *'), { target: { value: '01111111111' } });
    fireEvent.change(screen.getByPlaceholderText('العنوان بالتفصيل (الشارع، المنطقة، المدينة) *'), { target: { value: 'شارع 5 الهرم' } });
    await userEvent.click(screen.getByRole('button', { name: 'حفظ العميل' }));
    await waitFor(() => expect(writes.length).toBe(1));
    expect(writes[0].method).toBe('POST');
    expect(writes[0].url).toContain('/api/customers');
    expect(await screen.findByText('تم إضافة العميل')).toBeInTheDocument();
  });

  it('saves a phone typed in Arabic-Indic digits as ASCII, so lookups keep matching', async () => {
    mount();
    await screen.findByText('Mona');
    await userEvent.click(screen.getByRole('button', { name: /عميل جديد/ }));
    fireEvent.change(await screen.findByPlaceholderText('اسم العميل (بالعربي) *'), { target: { value: 'سارة' } });
    fireEvent.change(screen.getByPlaceholderText('رقم الموبايل *'), { target: { value: '٠١١١١١١١١١١' } });
    fireEvent.change(screen.getByPlaceholderText('العنوان بالتفصيل (الشارع، المنطقة، المدينة) *'), { target: { value: 'شارع 5 الهرم' } });
    await userEvent.click(screen.getByRole('button', { name: 'حفظ العميل' }));
    await waitFor(() => expect(writes.length).toBe(1));
    expect(writes[0].body.phone).toBe('01111111111');
  });
});
