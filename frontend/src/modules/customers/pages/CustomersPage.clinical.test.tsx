import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CustomersPage } from '@/modules/customers/pages/CustomersPage';
import { json } from '@/test/helpers';

/** The exact sentinel the customers list returns instead of clinical data for roles that may not see it. */
const RESTRICTED = 'Restricted (Pharmacist/Admin)';

const me = (role: string) => ({
  id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role, branch_id: 1,
  branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c',
});

const row = (over: Record<string, unknown> = {}) => ({
  id: 1, etag: '"e1"', code: '1', name_en: 'Mona', name_ar: 'منى', phone: '01001234567', email: '',
  address: 'شارع 1', allergies: '', chronic_conditions: '', notes: '', loyalty_points: 0, debt_balance: 0,
  credit_limit: null, next_refill_date: null, total_orders: 0, total_spent: 0, ...over,
});

function setup(role: string, rows: unknown[]) {
  const posts: any[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me(role)));
    if (url.includes('/api/customers') && init?.method === 'POST') {
      posts.push(JSON.parse(init.body));
      return Promise.resolve(json(200, { id: 2 }));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, rows));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><CustomersPage /></AppProvider>);
  return posts;
}

describe('CustomersPage clinical values in the Arabic UI', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('shows the restricted clinical values in Arabic for a cashier', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup('cashier', [row({ allergies: RESTRICTED, chronic_conditions: RESTRICTED })]);
    expect((await screen.findAllByText('محجوبة (صيدلي/مالك)')).length).toBe(2);
    expect(screen.queryByText(RESTRICTED)).toBeNull();
  });

  it('keeps the API wording in the English UI', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    setup('cashier', [row({ allergies: RESTRICTED, chronic_conditions: RESTRICTED })]);
    expect((await screen.findAllByText(RESTRICTED)).length).toBe(2);
  });

  it('reads the old N/A placeholder as no data recorded', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup('admin', [row({ allergies: 'N/A', chronic_conditions: '', notes: 'N/A' })]);
    expect((await screen.findAllByText('لا يوجد')).length).toBe(2);
    expect(screen.queryByText('N/A')).toBeNull();
  });

  it('saves an empty field empty instead of writing the N/A placeholder', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const posts = setup('admin', [row()]);
    await screen.findByText('Mona');
    await userEvent.click(screen.getByRole('button', { name: /Add Customer/i }));
    await userEvent.type(screen.getByPlaceholderText(/Customer name/i), 'Mona Said');
    await userEvent.type(screen.getByPlaceholderText(/Phone Number/i), '01001234567');
    await userEvent.type(screen.getByPlaceholderText(/Full address/i), 'Cairo');
    await userEvent.click(screen.getByRole('button', { name: /Save Customer/i }));
    expect(posts.length).toBe(1);
    expect(posts[0].email).toBe('');
    expect(posts[0].allergies).toBe('');
    expect(posts[0].chronic_conditions).toBe('');
    expect(posts[0].notes).toBe('');
  });
});
