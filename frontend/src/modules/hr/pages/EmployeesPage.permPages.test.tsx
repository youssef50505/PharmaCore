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

const adminUser = {
  id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin',
  branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
  permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
};

describe('EmployeesPage permission modal page coverage', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('offers an override row for every backend page, including sensitive ones like Controlled Drugs, and saves the deny', async () => {
    const saved: any[] = [];
    const fn = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, adminUser));
      if (url.includes('/api/users/2/permissions')) { saved.push(init?.body); return Promise.resolve(json(200, {})); }
      if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, []));
    });
    vi.stubGlobal('fetch', fn);
    render(<AppProvider><EmployeesPage /></AppProvider>);
    const ue = userEvent.setup();
    await ue.click(await screen.findByRole('button', { name: 'Custom permissions cashier' }));
    // Sensitive pages the modal used to omit: the owner could not deny them per employee.
    for (const label of ['Controlled Drugs', 'Payroll Run', 'General Ledger', 'Stock Transfers', 'Owner Digest', 'Insurance Accounts']) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    // Deny the Controlled Drugs page for this one employee, then save.
    const row = screen.getByText('Controlled Drugs').closest('div') as HTMLElement;
    await ue.click(Array.from(row.querySelectorAll('button')).find((b) => b.textContent === 'Deny')!);
    await ue.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    const body = JSON.parse(saved[0] as string);
    expect(body.deny).toContain('page:controlled');
    expect(body.allow).not.toContain('page:controlled');
  });
});
