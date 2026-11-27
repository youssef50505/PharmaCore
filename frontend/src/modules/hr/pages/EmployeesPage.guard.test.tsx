import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { EmployeesPage } from '@/modules/hr/pages/EmployeesPage';
import { json } from '@/test/helpers';

const staff = [
  { id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', phone: '', salary: 0, is_active: true, shift_schedule: '' },
  { id: 2, username: 'cashier', full_name_en: 'Cash', full_name_ar: 'كاشير', role: 'assistant', has_pin: true, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', phone: '', salary: 5000, is_active: true, shift_schedule: '' },
];

describe('EmployeesPage destructive actions', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('a double click on Clear PIN sends one request', async () => {
    const user = { id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['employees'], manage_staff: true, view_staff: true } };
    const fn = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/auth/pin/')) return new Promise((r) => setTimeout(() => r(json(200, {})), 50));
      if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    });
    vi.stubGlobal('fetch', fn);
    window.confirm = vi.fn(() => true);
    render(<AppProvider><EmployeesPage /></AppProvider>);
    const btn = await screen.findByRole('button', { name: 'Clear PIN cashier' });
    await userEvent.setup().dblClick(btn);
    await waitFor(() => expect(fn.mock.calls.filter((c: any[]) => String(c[0]).includes('/api/auth/pin/') && (c[1] as any)?.method === 'DELETE')).toHaveLength(1));
  });
});
