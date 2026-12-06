import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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

const BRANCHES = [
  { id: 1, name_en: 'Maadi Branch', name_ar: 'فرع المعادي', code: 'BR-MAD', address: '', phone: '', manager_name: '', is_main: true, is_active: true, total_sales: 0, total_transactions: 0, active_stock_units: 0 },
];

const SEEDED_SUPPLIERS = [{ id: 7, name_en: 'Ibnsina', name_ar: 'ابن سينا' }];

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('SuppliersPage first load', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  // The suppliers screen used to jump straight to "No suppliers yet" while its first requests were still in
  // flight, so a slow engine looked like an empty supplier book - and a pharmacist reading that would add a
  // supplier they already have. The desktop e2e read the screen right after the click and failed the same way.
  it('shows a busy state, not "No suppliers yet", while the first load is in flight', async () => {
    const user = userEvent.setup();
    let releaseSuppliers: (r: Response) => void = () => {};
    const pendingSuppliers = new Promise<Response>((resolve) => {
      releaseSuppliers = resolve;
    });
    const fn = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(200, ADMIN_USER));
      if (url.includes('/api/branches')) return Promise.resolve(jsonResponse(200, BRANCHES));
      if (url.includes('/api/notifications')) return Promise.resolve(jsonResponse(200, []));
      if (url.includes('/api/suppliers/payables')) return Promise.resolve(jsonResponse(200, { suppliers: [] }));
      if (url.includes('/api/suppliers')) return pendingSuppliers;
      return Promise.resolve(jsonResponse(200, []));
    });
    vi.stubGlobal('fetch', fn);

    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>,
    );

    // The page has asked for its data and is still waiting for it. Looking at the suppliers tab now must
    // not tell the pharmacist there are no suppliers.
    await waitFor(() => expect(fn).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: /Suppliers & Payables/ }));
    expect(screen.queryByText('No suppliers yet')).toBeNull();

    const busy = await screen.findByTestId('suppliers-loading');
    expect(busy.getAttribute('role')).toBe('status');
    expect(busy.getAttribute('aria-busy')).toBe('true');

    releaseSuppliers(jsonResponse(200, SEEDED_SUPPLIERS));

    expect(await screen.findByText('Ibnsina')).toBeTruthy();
    expect(screen.queryByTestId('suppliers-loading')).toBeNull();
    expect(screen.queryByText('No suppliers yet')).toBeNull();
  });

  // A failed request used to leave the screen on "No suppliers yet" forever. It must say the load failed and
  // offer a retry, and the retry must actually bring the suppliers in.
  it('says the load failed and offers a retry when one of the page requests fails', async () => {
    const user = userEvent.setup();
    let purchasesFail = true;
    const fn = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(200, ADMIN_USER));
      if (url.includes('/api/branches')) return Promise.resolve(jsonResponse(200, BRANCHES));
      if (url.includes('/api/notifications')) return Promise.resolve(jsonResponse(200, []));
      if (url.includes('/api/suppliers/payables')) return Promise.resolve(jsonResponse(200, { suppliers: [] }));
      if (url.includes('/api/suppliers')) return Promise.resolve(jsonResponse(200, SEEDED_SUPPLIERS));
      if (url.includes('/api/purchases')) {
        if (purchasesFail) {
          purchasesFail = false;
          return Promise.resolve(jsonResponse(500, { detail: 'engine hiccup' }));
        }
        return Promise.resolve(jsonResponse(200, []));
      }
      return Promise.resolve(jsonResponse(200, []));
    });
    vi.stubGlobal('fetch', fn);

    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>,
    );

    const failure = await screen.findByTestId('suppliers-load-error');
    expect(failure.textContent).toContain('Could not load suppliers');
    expect(screen.queryByText('No suppliers yet')).toBeNull();
    expect(screen.queryByTestId('suppliers-loading')).toBeNull();

    await user.click(screen.getByTestId('suppliers-retry'));

    await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    expect(await screen.findByText('Ibnsina')).toBeTruthy();
    expect(screen.queryByTestId('suppliers-load-error')).toBeNull();
  });

  // And a load that really does come back empty still says so.
  it('says there are no suppliers once a load completes with none', async () => {
    const user = userEvent.setup();
    const fn = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(200, ADMIN_USER));
      if (url.includes('/api/branches')) return Promise.resolve(jsonResponse(200, BRANCHES));
      if (url.includes('/api/notifications')) return Promise.resolve(jsonResponse(200, []));
      if (url.includes('/api/suppliers/payables')) return Promise.resolve(jsonResponse(200, { suppliers: [] }));
      if (url.includes('/api/suppliers')) return Promise.resolve(jsonResponse(200, []));
      return Promise.resolve(jsonResponse(200, []));
    });
    vi.stubGlobal('fetch', fn);

    render(
      <AppProvider>
        <SuppliersPage />
      </AppProvider>,
    );

    await user.click(await screen.findByRole('button', { name: /Suppliers & Payables/ }));
    expect(await screen.findByText('No suppliers yet')).toBeTruthy();
    expect(screen.queryByTestId('suppliers-loading')).toBeNull();
  });
});
