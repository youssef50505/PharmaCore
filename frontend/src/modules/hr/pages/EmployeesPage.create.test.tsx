import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { EmployeesPage } from '@/modules/hr/pages/EmployeesPage';
import { json } from '@/test/helpers';

const staff = [
  { id: 1, username: 'admin', full_name_en: 'Boss', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', phone: '', salary: 0, is_active: true, shift_schedule: '' },
];

function setup(role: string, posts: any[]) {
  const me = {
    id: 1, username: 'me', full_name_en: 'Me', full_name_ar: 'أنا', role,
    branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
    permissions: { pages: ['employees'], manage_staff: true, view_staff: true },
  };
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/users')) {
      if (init?.method === 'POST') {
        posts.push(JSON.parse(init.body));
        return Promise.resolve(json(200, { id: 9, username: 'newbie' }));
      }
      return Promise.resolve(json(200, staff));
    }
    if (url.includes('/api/branches')) return Promise.resolve(json(200, [{ id: 1, name_en: 'Main', name_ar: 'الرئيسي', is_main: true }]));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><EmployeesPage /></AppProvider>);
}

async function fillAndSubmit(user: any) {
  await user.click(await screen.findByRole('button', { name: /add employee/i }));
  await user.type(screen.getByLabelText('Username'), 'newbie');
  await user.type(screen.getByLabelText('Password'), 'secret123');
  await user.type(screen.getByLabelText('Full Name (EN)'), 'Newbie');
  await user.type(screen.getByLabelText('Full Name (AR)'), 'نيوبي');
  await user.click(screen.getByRole('button', { name: /create account/i }));
}

describe('EmployeesPage creating an account', () => {
  beforeEach(() => localStorage.clear());

  it('a manager without ownership creates the account without a salary, which the API would refuse', async () => {
    const posts: any[] = [];
    setup('shift_manager', posts);
    const user = userEvent.setup();
    await fillAndSubmit(user);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).not.toHaveProperty('salary');
    expect(posts[0].username).toBe('newbie');
    expect(screen.queryByLabelText('Monthly Salary (EGP)')).not.toBeInTheDocument();
  });

  it('the owner still sets the salary on the same form', async () => {
    const posts: any[] = [];
    setup('admin', posts);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /add employee/i }));
    const salary = screen.getByLabelText('Monthly Salary (EGP)');
    // #1868: the field used to open holding 10000, so an account nobody priced was paid 10000.
    expect(salary).toHaveValue('');
    expect(salary).toBeRequired();
    await user.clear(salary);
    await user.type(salary, '7500');
    await user.type(screen.getByLabelText('Username'), 'newbie');
    await user.type(screen.getByLabelText('Password'), 'secret123');
    await user.type(screen.getByLabelText('Full Name (EN)'), 'Newbie');
    await user.type(screen.getByLabelText('Full Name (AR)'), 'نيوبي');
    await user.click(screen.getByRole('button', { name: /create account/i }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].salary).toBe(7500);
  });

  it('the owner cannot create an account without stating a salary', async () => {
    const posts: any[] = [];
    setup('admin', posts);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /add employee/i }));
    await user.type(screen.getByLabelText('Username'), 'newbie');
    await user.type(screen.getByLabelText('Password'), 'secret123');
    await user.type(screen.getByLabelText('Full Name (EN)'), 'Newbie');
    await user.type(screen.getByLabelText('Full Name (AR)'), 'نيوبي');
    await user.click(screen.getByRole('button', { name: /create account/i }));
    // nothing is sent, so no account exists to be paid a number nobody typed
    await waitFor(() => expect(screen.getByLabelText('Username')).toBeInTheDocument());
    expect(posts).toHaveLength(0);
  });
});
