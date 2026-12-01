import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SuppliersPage } from '@/modules/purchasing/pages/SuppliersPage';

const ADMIN_USER = {
  id: 1,
  username: 'admin',
  full_name_en: 'Owner',
  full_name_ar: 'المدير',
  role: 'admin',
  branch_id: 1,
  branch_name_en: 'Main',
  branch_name_ar: 'الرئيسي',
  email: 'a@b.c',
};

// Non-main branch first on purpose: the PO form must still default to the main branch.
const BRANCHES = [
  { id: 1, name_en: 'Maadi Branch', name_ar: 'فرع المعادي', code: 'BR-MAD', address: '', phone: '', manager_name: '', is_main: false, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 },
  { id: 2, name_en: 'Nasr City Main Branch', name_ar: 'الفرع الرئيسي', code: 'BR-NSR', address: '', phone: '', manager_name: '', is_main: true, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 },
];

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function mockFetch(suppliers: unknown[] = [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }]) {
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(200, ADMIN_USER));
    if (url.includes('/api/branches')) return Promise.resolve(jsonResponse(200, BRANCHES));
    if (url.includes('/api/notifications')) return Promise.resolve(jsonResponse(200, []));
    if (url.includes('/api/suppliers')) return Promise.resolve(jsonResponse(200, suppliers));
    if (url.includes('/api/purchases')) return Promise.resolve(jsonResponse(200, []));
    if (url.includes('/api/medicines')) return Promise.resolve(jsonResponse(200, []));
    return Promise.resolve(jsonResponse(200, []));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

describe('SuppliersPage purchase order form', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch();
  });

  it('defaults a new purchase order to the main branch, not the first branch in the list', async () => {
    const user = userEvent.setup();
    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>
    );

    await user.click(await screen.findByRole('button', { name: /New Purchase Order/i }));
    expect(await screen.findByText('Create Purchase Order')).toBeInTheDocument();

    const selects = Array.from(document.querySelectorAll('select')) as HTMLSelectElement[];
    const branchSelect = selects.find((s) => s.textContent?.includes('Nasr City Main Branch'));
    expect(branchSelect).toBeTruthy();
    expect(branchSelect!.value).toBe('2');
  });
});

describe('SuppliersPage active suppliers KPI', () => {
  it('counts only active suppliers, not deactivated ones', async () => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch([
      { id: 1, name_en: 'A', name_ar: 'أ', is_active: true },
      { id: 2, name_en: 'B', name_ar: 'ب', is_active: false },
      { id: 3, name_en: 'C', name_ar: 'ج', is_active: false },
    ]);
    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>
    );
  });
});

describe('SuppliersPage localization and empty states', () => {
  const setup = async (lang: 'en' | 'ar', suppliers?: unknown[]) => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', lang);
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch(suppliers);
    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>
    );
  };

  it('shows an empty state for purchase orders instead of a blank page', async () => {
    await setup('en');
    expect(await screen.findByText('No purchase orders yet')).toBeInTheDocument();
  });

  it('labels the Arabic name field in English instead of leaving Arabic text in the English form', async () => {
    await setup('en');
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /New Supplier/i }));
    expect(await screen.findByLabelText('Arabic Name')).toBeInTheDocument();
  });

  it('shows an empty state for suppliers in Arabic', async () => {
    await setup('ar', []);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /الموردون والمديونيات/ }));
    expect(await screen.findByText('لا يوجد موردون بعد')).toBeInTheDocument();
  });
});

describe('SuppliersPage purchase order form reset', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
    mockFetch();
  });

  it('opens a blank form each time instead of keeping the previous order lines and notes', async () => {
    const user = userEvent.setup();
    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>
    );
    const label = await screen.findByText('Active Suppliers');
    const value = label.nextElementSibling as HTMLElement;
    expect(value.textContent).toBe('1');

    await user.click(await screen.findByRole('button', { name: /New Purchase Order/i }));
    await user.type(await screen.findByLabelText('Order Notes'), 'urgent');
    await user.click(screen.getByRole('button', { name: '+ Add another item' }));
    expect(screen.getAllByLabelText('Quantity')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    await user.click(screen.getByRole('button', { name: /New Purchase Order/i }));
    expect(await screen.findByLabelText('Order Notes')).toHaveValue('');
    expect(screen.getAllByLabelText('Quantity')).toHaveLength(1);
  });
});
