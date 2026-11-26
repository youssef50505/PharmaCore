import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { Layout } from './Layout';
import type { AuthUser } from '../types';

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

function mockSessionFetch(user: AuthUser) {
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(200, user));
    if (url.includes('/api/branches')) return Promise.resolve(jsonResponse(200, []));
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

  it('restricts a cashier to POS, customers and hours', async () => {
    mockSessionFetch(
      makeUser({
        role: 'cashier',
        permissions: { ...FULL_PERMS, see_profit: false, manage_staff: false, view_staff: false, pages: ['pos', 'customers', 'hours'] },
      })
    );
    renderLayout();

    const nav = screen.getByRole('navigation');
    await within(nav).findByText('Point of Sale (POS)');
    expect(within(nav).getByText('Customers & Patients')).toBeInTheDocument();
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
