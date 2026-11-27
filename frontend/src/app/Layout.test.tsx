import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { Layout } from '@/app/Layout';
import type { AuthUser } from '@/shared/types';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function makeUser(overrides: Partial<AuthUser>): AuthUser {
  return {
    id: 1,
    username: 'user',
    full_name_en: 'Test User',
    full_name_ar: 'مستخدم',
    role: 'admin',
    branch_id: 1,
    branch_name_en: 'Main',
    branch_name_ar: 'الرئيسي',
    email: 'u@b.c',
    ...overrides,
  };
}

function mockSessionFetch(user: AuthUser, branches: unknown[] = []) {
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(200, user));
    if (url.includes('/api/branches')) return Promise.resolve(jsonResponse(200, branches));
    if (url.includes('/api/notifications')) return Promise.resolve(jsonResponse(200, []));
    return Promise.resolve(jsonResponse(200, []));
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

function renderLayout() {
  localStorage.setItem('pharmacore_token', 'tok');
  return render(
    <AppProvider>
      <Layout>
        <div>page content</div>
      </Layout>
    </AppProvider>
  );
}

const FULL_PERMS = {
  see_profit: true,
  close_shift: true,
  see_expected_cash: true,
  manage_staff: true,
  view_staff: true,
  purchases: true,
  finance: true,
};

describe('Layout role menus', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('shows every nav item to an admin with the full page list', async () => {
    mockSessionFetch(
      makeUser({
        role: 'admin',
        permissions: {
          ...FULL_PERMS,
          pages: [
            'dashboard', 'pos', 'medicines', 'inventory', 'expirations', 'suppliers',
            'customers', 'finance', 'employees', 'reports', 'notifications', 'barcodes',
            'branches', 'security', 'shifts', 'hours', 'settings',
          ],
        },
      })
    );
    renderLayout();

    const nav = screen.getByRole('navigation');
    await within(nav).findByText('Dashboard');
    for (const label of [
      'Point of Sale (POS)', 'Medicines', 'Inventory', 'Expirations (FEFO)',
      'Suppliers & Purchasing', 'Customers & Patients', 'Financial Management',
      'Employees & Shifts', 'Reports & Analytics', 'Notifications & Alerts',
      'Barcode & QR Studio', 'Branch Management', 'Security & Backup',
      'Shift & Cash Drawer', 'My Hours', 'Settings',
    ]) {
      expect(within(nav).getByText(label)).toBeInTheDocument();
    }
  });

  it('shows all nav items when permissions are not set', async () => {
    mockSessionFetch(makeUser({ role: 'admin', permissions: undefined }));
    renderLayout();

    const nav = screen.getByRole('navigation');
    await within(nav).findByText('Dashboard');
    expect(within(nav).getByText('Settings')).toBeInTheDocument();
  });

  it('restricts an assistant to POS and hours', async () => {
    mockSessionFetch(
      makeUser({
        role: 'assistant',
        permissions: { ...FULL_PERMS, see_profit: false, manage_staff: false, view_staff: false, pages: ['pos', 'hours'] },
      })
    );
    renderLayout();

    const nav = screen.getByRole('navigation');
    await within(nav).findByText('Point of Sale (POS)');
    expect(within(nav).getByText('My Hours')).toBeInTheDocument();

    for (const label of ['Dashboard', 'Medicines', 'Suppliers & Purchasing', 'Financial Management', 'Employees & Shifts', 'Settings']) {
      expect(within(nav).queryByText(label)).not.toBeInTheDocument();
    }
  });

  it('restricts a delivery user to only My Hours', async () => {
    mockSessionFetch(
      makeUser({
        role: 'delivery',
        permissions: { ...FULL_PERMS, see_profit: false, manage_staff: false, view_staff: false, purchases: false, finance: false, pages: ['hours'] },
      })
    );
    renderLayout();

    const nav = screen.getByRole('navigation');
    await within(nav).findByText('My Hours');
    for (const label of ['Dashboard', 'Point of Sale (POS)', 'Medicines', 'Settings']) {
      expect(within(nav).queryByText(label)).not.toBeInTheDocument();
    }
  });
});


describe('Layout branch picker visibility', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  const branches = [
    { id: 1, name_en: 'Main', name_ar: 'الرئيسي' },
    { id: 2, name_en: 'Second', name_ar: 'الثاني' },
  ];

  it('hides the all-branches picker when only one branch exists', async () => {
    mockSessionFetch(makeUser({ role: 'admin' }), branches.slice(0, 1));
    renderLayout();
    await screen.findByText('page content');
    expect(screen.queryByLabelText('All Branches')).not.toBeInTheDocument();
  });

  it('shows the picker when more than one branch exists', async () => {
    mockSessionFetch(makeUser({ role: 'admin' }), branches);
    renderLayout();
    await screen.findByText('page content');
    expect(await screen.findByLabelText('All Branches')).toBeInTheDocument();
  });
});
