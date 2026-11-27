import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '../context/AppContext';
import { LoginView, loginErrorText } from './LoginView';
import { getStoredToken } from '../api';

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

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function renderLogin() {
  return render(
    <AppProvider>
      <LoginView />
    </AppProvider>
  );
}

describe('LoginView', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  it('submits the entered credentials and stores the returned token', async () => {
    const user = userEvent.setup();
    (fetch as any).mockResolvedValueOnce(jsonResponse(200, { access_token: 'tok-9', user: ADMIN_USER }));
    renderLogin();

    const usernameInput = screen.getByDisplayValue('admin');
    const passwordInput = screen.getByDisplayValue('admin123');
    await user.clear(usernameInput);
    await user.type(usernameInput, 'youssef');
    await user.clear(passwordInput);
    await user.type(passwordInput, 's3cret');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => expect(getStoredToken()).toBe('tok-9'));
    const [url, opts] = (fetch as any).mock.calls[0];
    expect(url).toBe('/api/auth/login');
    expect(JSON.parse(opts.body as string)).toEqual({ username: 'youssef', password: 's3cret' });
  });

  it('shows the server error on a failed login', async () => {
    const user = userEvent.setup();
    (fetch as any).mockResolvedValueOnce(jsonResponse(401, { detail: 'Invalid username or password' }));
    renderLogin();

    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByText('Invalid username or password')).toBeInTheDocument();
    expect(getStoredToken()).toBeNull();
  });

  it('fills the form when a demo role is clicked', async () => {
    const user = userEvent.setup();
    renderLogin();

    await user.click(screen.getByText('Pharmacist'));

    expect(screen.getByDisplayValue('pharmacist')).toBeInTheDocument();
    expect(screen.getByDisplayValue('pharma123')).toBeInTheDocument();
  });

  it('labels the fields, toggles password visibility and focuses the username', async () => {
    const user = userEvent.setup();
    renderLogin();
    const pw = screen.getByLabelText(/password|كلمة المرور/i, { selector: 'input' });
    expect(pw).toHaveAttribute('type', 'password');
    expect(pw).toHaveAttribute('autocomplete', 'current-password');
    expect(document.activeElement).toBe(screen.getByLabelText(/username|اسم المستخدم/i));
    await user.click(screen.getByRole('button', { name: /show password|إظهار كلمة المرور/i }));
    expect(pw).toHaveAttribute('type', 'text');
  });

  it('announces a failed login as an alert', async () => {
    const user = userEvent.setup();
    (fetch as any).mockResolvedValueOnce(jsonResponse(401, { detail: 'Invalid username or password.' }));
    renderLogin();
    await user.click(screen.getByRole('button', { name: /sign in/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid username or password.');
  });
});

describe('loginErrorText', () => {
  it('speaks Arabic when the screen is Arabic and leaves English alone', () => {
    expect(loginErrorText('Invalid username or password.', true)).toBe('اسم المستخدم أو كلمة المرور غلط.');
    expect(loginErrorText('Too many failed attempts. Try again in 42 seconds.', true)).toContain('42');
    expect(loginErrorText('Failed to fetch', true)).toContain('مفيش اتصال');
    expect(loginErrorText('Account is deactivated. Contact administrator.', true)).toContain('موقوف');
    expect(loginErrorText('Invalid username or password.', false)).toBe('Invalid username or password.');
  });
});

