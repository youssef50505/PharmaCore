import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { EmployeesPage } from '@/modules/hr/pages/EmployeesPage';
import { json } from '@/test/helpers';

const staff = [
  { id: 2, username: 'nour', full_name_en: 'Nour', full_name_ar: 'نور', role: 'assistant', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', phone: '', salary: 6000, is_active: true, shift_schedule: '', overtime_limit_hours: 160, overtime_multiplier: 1.5, insured_salary: 5000 },
];

function setup(role: string) {
  const me = {
    id: 1, username: 'me', full_name_en: 'Me', full_name_ar: 'أنا', role,
    branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
    permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
  };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/users')) return Promise.resolve(json(200, staff));
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', is_main: true }]));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><EmployeesPage /></AppProvider>);
}

// Every control below is answered 403 owner_only by the API for a non-owner, so the page must not
// offer it: salary and its three fields, the contract/salary-history modal, PIN reset, the role
// promotion to admin, and the two settings toggles (PUT /api/settings is admin-only).
describe('EmployeesPage owner-only controls', () => {
  beforeEach(() => localStorage.clear());

  it('a manager with manage_staff is not offered the controls the API refuses him', async () => {
    setup('shift_manager');
    expect(await screen.findByText('Nour')).toBeInTheDocument();
    expect(screen.queryByLabelText('Overtime limit nour')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Overtime multiplier nour')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Insured salary nour')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Employment & contract nour')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Clear PIN nour')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Automatic check-out')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Allow the pharmacist assistant to handle purchases/)).not.toBeInTheDocument();
    // no promotion to an owner account from the row select or the create form
    const selects = screen.getAllByLabelText(/Role/);
    for (const select of selects) {
      const values = Array.from(select.querySelectorAll('option')).map((o) => (o as HTMLOptionElement).value);
      expect(values).not.toContain('admin');
    }
  });

  it('the owner still gets all of them', async () => {
    setup('admin');
    expect(await screen.findByText('Nour')).toBeInTheDocument();
    expect(screen.getByLabelText('Overtime limit nour')).toBeInTheDocument();
    expect(screen.getByLabelText('Overtime multiplier nour')).toBeInTheDocument();
    expect(screen.getByLabelText('Insured salary nour')).toBeInTheDocument();
    expect(screen.getByLabelText('Employment & contract nour')).toBeInTheDocument();
    expect(screen.getByLabelText('Automatic check-out')).toBeInTheDocument();
    expect(screen.getByLabelText(/Allow the pharmacist assistant to handle purchases/)).toBeInTheDocument();
  });

  it('an account created with the older owner role gets the whole management section', async () => {
    setup('owner');
    // the staff list only holds Nour (assistant); the point is the page renders the owner's view
    expect(await screen.findByText('Nour')).toBeInTheDocument();
    expect(screen.getByLabelText('Overtime limit nour')).toBeInTheDocument();
    // the settings toggles follow PUT /api/settings; the owner alias now passes that admin guard
    // (ROLE_ALIASES owner -> admin), so the page must offer them to the owner account too
    expect(screen.getByLabelText('Automatic check-out')).toBeInTheDocument();
    expect(screen.getByLabelText(/Allow the pharmacist assistant to handle purchases/)).toBeInTheDocument();
  });
});
