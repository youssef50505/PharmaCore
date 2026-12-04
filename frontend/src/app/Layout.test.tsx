import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { Layout } from '@/app/Layout';
import type { DesktopEngineStatus } from '@/shared/lib/desktop';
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

describe('Layout desktop IPC integration', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  afterEach(() => {
    delete window.pharmacoreDesktop;
  });

  it('subscribes to onNavigate and onStatusChange, shows engine error banner with restart button, and unsubscribes on unmount', async () => {
    let statusCb: ((s: DesktopEngineStatus) => void) | undefined;
    let navCb: ((p: string) => void) | undefined;
    const unsubStatus = vi.fn();
    const unsubNav = vi.fn();
    const restartBackend = vi.fn(async () => ({ ok: true }));

    window.pharmacoreDesktop = {
      isDesktop: true,
      platform: 'win32',
      appVersion: '2.0.0',
      getConfig: vi.fn(),
      saveConfig: vi.fn(),
      getStatus: vi.fn(async () => ({
        state: 'running',
        mode: 'local',
        apiUrl: 'http://127.0.0.1:18420',
        restarts: 0,
        version: '2.0.0',
        isPackaged: true,
      })),
      listPrinters: vi.fn(),
      printSilent: vi.fn(),
      printReceiptHtml: vi.fn(),
      printTestReceipt: vi.fn(),
      openCashDrawer: vi.fn(),
      openPath: vi.fn(),
      getLogs: vi.fn(),
      listLocalBackups: vi.fn(),
      exportBackupToDisk: vi.fn(),
      checkConnection: vi.fn(),
      discoverLanServers: vi.fn(),
      restartBackend,
      checkForUpdates: vi.fn(),
      onStatusChange: vi.fn((cb) => {
        statusCb = cb;
        return unsubStatus;
      }),
      onNavigate: vi.fn((cb) => {
        navCb = cb;
        return unsubNav;
      }),
    };

    mockSessionFetch(makeUser({ role: 'admin' }));
    const user = userEvent.setup();
    const { unmount } = renderLayout();

    await screen.findByText('page content');
    expect(screen.queryByTestId('desktop-engine-banner')).not.toBeInTheDocument();

    act(() => {
      navCb?.('settings');
    });
    await waitFor(() => expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('Settings'));

    act(() => {
      statusCb?.({
        state: 'error',
        mode: 'local',
        apiUrl: 'http://127.0.0.1:18420',
        restarts: 2,
        lastError: 'Port 18420 busy',
        version: '2.0.0',
        isPackaged: true,
      });
    });

    const banner = await screen.findByTestId('desktop-engine-banner');
    expect(banner).toHaveTextContent('Port 18420 busy');

    await user.click(within(banner).getByRole('button', { name: /Restart/i }));
    expect(restartBackend).toHaveBeenCalledTimes(1);

    unmount();
    expect(unsubStatus).toHaveBeenCalledTimes(1);
    expect(unsubNav).toHaveBeenCalledTimes(1);
  });

  it('ignores a desktop menu navigation to a page the signed-in person may not open', async () => {
    let navCb: ((p: string) => void) | undefined;
    window.pharmacoreDesktop = {
      isDesktop: true,
      platform: 'win32',
      appVersion: '2.0.0',
      getConfig: vi.fn(),
      saveConfig: vi.fn(),
      getStatus: vi.fn(async () => ({
        state: 'running',
        mode: 'local',
        apiUrl: 'http://127.0.0.1:18420',
        restarts: 0,
        version: '2.0.0',
        isPackaged: true,
      })),
      listPrinters: vi.fn(),
      printSilent: vi.fn(),
      printReceiptHtml: vi.fn(),
      printTestReceipt: vi.fn(),
      openCashDrawer: vi.fn(),
      openPath: vi.fn(),
      getLogs: vi.fn(),
      listLocalBackups: vi.fn(),
      exportBackupToDisk: vi.fn(),
      checkConnection: vi.fn(),
      discoverLanServers: vi.fn(),
      restartBackend: vi.fn(async () => ({ ok: true })),
      checkForUpdates: vi.fn(),
      onStatusChange: vi.fn(() => () => {}),
      onNavigate: vi.fn((cb) => {
        navCb = cb;
        return () => {};
      }),
    };

    mockSessionFetch(
      makeUser({
        role: 'assistant',
        permissions: { ...FULL_PERMS, see_profit: false, manage_staff: false, view_staff: false, pages: ['pos', 'hours'] },
      })
    );
    renderLayout();

    await screen.findByText('page content');

    // an allowed page still navigates
    act(() => {
      navCb?.('hours');
    });
    await waitFor(() => expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('My Hours'));

    // a page outside the person's permissions is refused, like a hand-pasted deep link
    act(() => {
      navCb?.('settings');
    });
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('My Hours');
  });
});

describe('Responsive Sidebar collapse & grouping', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('toggles collapsed mini-rail state and persists pharmacore_sidebar_collapsed', async () => {
    mockSessionFetch(makeUser({ role: 'admin' }));
    const user = userEvent.setup();
    renderLayout();

    await screen.findByText('page content');
    const aside = document.querySelector('aside');
    expect(aside).toHaveAttribute('data-collapsed', 'false');

    const collapseBtn = screen.getByTestId('sidebar-collapse-toggle');
    await user.click(collapseBtn);
    expect(aside).toHaveAttribute('data-collapsed', 'true');
    expect(localStorage.getItem('pharmacore_sidebar_collapsed')).toBe('1');

    await user.click(collapseBtn);
    expect(aside).toHaveAttribute('data-collapsed', 'false');
    expect(localStorage.getItem('pharmacore_sidebar_collapsed')).toBe('0');
  });

  it('hides empty section headers for restricted roles', async () => {
    mockSessionFetch(
      makeUser({
        role: 'delivery',
        permissions: { ...FULL_PERMS, see_profit: false, manage_staff: false, view_staff: false, purchases: false, finance: false, pages: ['hours'] },
      })
    );
    renderLayout();

    const nav = screen.getByRole('navigation');
    await within(nav).findByText('My Hours');
    expect(within(nav).getByText('Team & HR')).toBeInTheDocument();
    expect(within(nav).queryByText('Pharmacy & Stock')).not.toBeInTheDocument();
    expect(within(nav).queryByText('System & Admin')).not.toBeInTheDocument();
  });
});
