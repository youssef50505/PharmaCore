import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BATCH = {
  id: 3, medicine_id: 5, batch_number: 'B1', quantity: 4, expiry_date: '2026-01-01', days_left: -30,
  medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  cost_value: 40, status: 'expired', supplier_name: 'Alpha Pharma',  // the return path without a picker (#1922)
};
const DATA = { counts: { expired: 1, critical_30: 0, warning_90: 0, safe: 0, expired_value: 40, near_expiry_value: 0 }, buckets: { expired: [BATCH], critical_30: [], warning_90: [], safe: [] } };

const setup = (lang: 'en' | 'ar') => {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  const confirmSpy = vi.fn(() => true);
  vi.stubGlobal('confirm', confirmSpy);
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') return Promise.resolve(json(200, { status: 'disposed', cleared_quantity: 4 }));
    if (url.includes('/api/expirations')) return Promise.resolve(json(200, DATA));
    if (url.includes('/api/inventory/expiry-discounts')) return Promise.resolve(json(200, { rows: [] }));
    return Promise.resolve(json(200, []));
  }));
  return confirmSpy;
};

describe('Expirations page in Arabic shows no hardcoded English', () => {
  beforeEach(() => {
    setup('ar');
  });

  it('bucket cards, table headers, search and export are Arabic', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('بنادول');
    expect(screen.getByText(/منتهي الصلاحية/)).toBeInTheDocument();
    expect(screen.getByText('تاريخ الصلاحية')).toBeInTheDocument();
    expect(screen.getByText('رقم التشغيلة')).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/بحث في التشغيلات/)).toBeInTheDocument();
    expect(screen.getByText(/تقرير الصلاحيات/)).toBeInTheDocument();
    expect(screen.queryByText(/Expired \(Blocked at POS\)/)).not.toBeInTheDocument();
    expect(screen.queryByText('Expiry Date')).not.toBeInTheDocument();
    expect(screen.queryByText(/Expiration Report PDF/)).not.toBeInTheDocument();
  });

  it('action buttons are Arabic', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('بنادول');
    expect(screen.getByRole('button', { name: /مرتجع للمورد/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /إعدام/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Dispose$/ })).not.toBeInTheDocument();
  });

  it('the dispose confirmation asks in Arabic, not English', async () => {
    const confirmSpy = setup('ar');
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('بنادول');
    fireEvent.click(screen.getByRole('button', { name: /إعدام/ }));
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    const msg = confirmSpy.mock.calls[0][0] as string;
    expect(msg).toContain('تأكيد إعدام التشغيلة');
    // no Latin sentence leaks into a destructive-action dialog in the Arabic UI
    expect(msg).not.toMatch(/[A-Za-z]{4,}/);
  });

  it('the return-to-supplier confirmation asks in Arabic, not English', async () => {
    const confirmSpy = setup('ar');
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('بنادول');
    fireEvent.click(screen.getByRole('button', { name: /مرتجع للمورد/ }));
    const msg = confirmSpy.mock.calls[0][0] as string;
    expect(msg).toContain('تأكيد إرجاع التشغيلة دي للمورد');
    expect(msg).not.toMatch(/[A-Za-z]{4,}/);
  });

  it('the success toast after disposing is Arabic', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('بنادول');
    fireEvent.click(screen.getByRole('button', { name: /إعدام/ }));
    await waitFor(() => expect(screen.getByText('تم إعدام التشغيلة')).toBeInTheDocument());
    expect(screen.queryByText('Batch marked disposed')).not.toBeInTheDocument();
  });

  it('days-left text is Arabic ("منذ N يوم") and keeps the number', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('بنادول');
    expect(screen.getByText(/منذ ٣٠ يوم/)).toBeInTheDocument();
    expect(screen.queryByText(/30d ago/)).not.toBeInTheDocument();
  });
});

describe('Expirations page in English keeps English strings', () => {
  beforeEach(() => {
    setup('en');
  });

  it('the dispose confirmation asks in English', async () => {
    const confirmSpy = setup('en');
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Panadol');
    fireEvent.click(screen.getByRole('button', { name: /^Dispose$/ }));
    expect(confirmSpy.mock.calls[0][0]).toMatch(/Confirm disposing this batch/);
  });

  it('labels and success toast are English', async () => {
    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Panadol');
    expect(screen.getByText(/Expired \(Blocked at POS\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Dispose$/ }));
    await waitFor(() => expect(screen.getByText('Batch marked disposed')).toBeInTheDocument());
  });
});
