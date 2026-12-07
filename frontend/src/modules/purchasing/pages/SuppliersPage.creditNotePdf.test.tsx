import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';

// The credit note is a document the supplier receives, and the server could print it while nothing in the screen ever
// asked for the file (#1831). This pins the button that asks for it: the right note, the right language, the right name.
vi.mock('@/shared/api/api', async (importOriginal) => {
  const actual: any = await importOriginal();
  return { ...actual, apiDownload: vi.fn(async () => undefined) };
});

import { apiDownload } from '@/shared/api/api';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const SUPPLIER = { id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', contact_person: '', phone: '', address: '', payment_terms: 'Net 30', balance_due: 4300, is_active: true };
const NOTE = { id: 41, credit_number: 'CN-00041', quantity: 2, unit: 'box', amount: 120.5, applied_amount: 0,
               unapplied_credit: 120.5, reason: 'damaged', medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول',
               created_at: '2026-12-06T10:00:00' };

const BASE_STATEMENT = {
  supplier_id: 7, name_en: 'PharmaOverseas', name_ar: 'فارما أوفرسيز', payment_terms: 'Net 30', is_active: true,
  balance_due: 4300, credit_available: 0, total_purchased: 0, total_paid: 0, purchase_orders: [], payments: [],
};

function j(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

function mockFetch() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(j(200, ADMIN));
    if (url.includes('/api/branches')) return Promise.resolve(j(200, []));
    if (url.includes('/api/notifications')) return Promise.resolve(j(200, []));
    if (url.includes('/statement')) return Promise.resolve(j(200, BASE_STATEMENT));
    if (url.includes('/credit-notes')) return Promise.resolve(j(200, [NOTE]));
    if (url.includes('/price-history') || url.includes('/returnable-batches')) return Promise.resolve(j(200, []));
    if (url.includes('/api/suppliers')) return Promise.resolve(j(200, [SUPPLIER]));
    return Promise.resolve(j(200, []));
  }));
}

describe('SuppliersPage credit note PDF', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.mocked(apiDownload).mockClear();
  });

  it('downloads the credit note in the language on screen', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch();
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    await user.click(await screen.findByRole('button', { name: /Statement/ }));
    await user.click(await screen.findByRole('button', { name: 'Credit note PDF CN-00041' }));
    expect(apiDownload).toHaveBeenCalledWith('/api/suppliers/7/credit-notes/41/pdf?lang=en', 'CN-00041.pdf');
  });

  it('asks for the Arabic document when the screen is Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch();
    const user = userEvent.setup();
    render(<AppProvider><SuppliersPage /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: /الموردون والمديونيات/ }));
    await user.click(await screen.findByRole('button', { name: /كشف حساب/ }));
    await user.click(await screen.findByRole('button', { name: 'إشعار دائن PDF CN-00041' }));
    expect(apiDownload).toHaveBeenCalledWith('/api/suppliers/7/credit-notes/41/pdf?lang=ar', 'CN-00041.pdf');
  });
});
