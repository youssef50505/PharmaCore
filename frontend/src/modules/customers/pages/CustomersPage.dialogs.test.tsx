import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const customer = {
  id: 5, etag: '"e5"', code: '5', name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550101', email: '',
  address: 'Cairo', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0,
};

function setup() {
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (init?.method && init.method !== 'GET') return Promise.resolve(json(200, { ...customer }));
    if (url.includes('/purchases')) return Promise.resolve(json(200, []));
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [{ ...customer }]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
}

describe('CustomersPage: the modals are dialogs, not overlays that look like them', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('the add-customer modal takes focus, keeps Tab inside, closes on Escape and gives focus back', async () => {
    setup();
    const opener = await screen.findByRole('button', { name: /add customer/i });
    opener.focus();
    await userEvent.click(opener);

    const dialog = await screen.findByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog).toHaveAccessibleName('Add Customer / Patient');
    // focus lands on the first field, not on the page behind the overlay
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect((document.activeElement as HTMLInputElement).placeholder).toMatch(/Customer name/);

    // Shift+Tab from the first focusable wraps to the last one inside the dialog
    const focusables = dialog.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])');
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    first.focus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(last);
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(first);

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it('the edit modal is a dialog and Escape closes it', async () => {
    setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /edit/i }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog).toHaveAccessibleName('Edit customer');
    expect(dialog.contains(document.activeElement)).toBe(true);

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('customer-edit')).toBeNull());
  });

  it('the purchase-history modal is a dialog and Escape closes it', async () => {
    setup();
    await screen.findByText('Mona Adel');
    await userEvent.click(screen.getByRole('button', { name: /history|سجل/i }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog).toHaveAccessibleName(/Purchases/);

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});
