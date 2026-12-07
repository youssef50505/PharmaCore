import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { LoginView, loginErrorText } from '@/modules/auth/components/LoginView';
import { getStoredToken } from '@/shared/api/api';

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

function renderLogin(demoMode = false) {
  return render(
    <AppProvider>
      <LoginView demoMode={demoMode} />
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

    const usernameInput = screen.getByLabelText(/اسم المستخدم|username/i);
    const passwordInput = screen.getByLabelText(/كلمة المرور|password/i, { selector: 'input' });
    await user.type(usernameInput, 'youssef');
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

    await user.type(screen.getByLabelText(/اسم المستخدم|username/i), 'youssef');
    await user.type(screen.getByLabelText(/كلمة المرور|password/i, { selector: 'input' }), 'wrong');
    await user.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByText('Invalid username or password')).toBeInTheDocument();
    expect(getStoredToken()).toBeNull();
  });

  it('fills the form when a demo role is clicked', async () => {
    const user = userEvent.setup();
    renderLogin(true);

    await user.click(screen.getByText('Pharmacist'));

    expect(screen.getByDisplayValue('pharmacist')).toBeInTheDocument();
    expect(screen.getByDisplayValue('pharma123')).toBeInTheDocument();
  });

  it('hides the demo tiles unless demo mode is explicitly on', () => {
    renderLogin();
    expect(screen.queryByText(/Quick Demo Roles|تجريبية/)).not.toBeInTheDocument();
    expect((screen.getByLabelText(/اسم المستخدم|username/i) as HTMLInputElement).value).toBe('');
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
    await user.type(screen.getByLabelText(/اسم المستخدم|username/i), 'youssef');
    await user.type(screen.getByLabelText(/كلمة المرور|password/i, { selector: 'input' }), 'wrong');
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

  it('tells the first person on an empty database that there are no accounts yet', () => {
    const sentence = 'لسه مفيش حسابات، فمفيش حاجة تتسجل بيها. اعمل حساب المالك.';
    expect(loginErrorText({ code: 'no_accounts_yet', message: sentence }, true)).toBe(sentence);
    expect(loginErrorText({ code: 'no_accounts_yet', message: '' }, true)).toContain('مفيش حسابات');
  });
});


describe('the sign-in screen reads the refusal code, not the sentence', () => {
  it('says the password is wrong even when the server words the refusal differently', () => {
    expect(loginErrorText({ message: 'Nope, that is not your password.', code: 'invalid_credentials' }, true))
      .toBe('اسم المستخدم أو كلمة المرور غلط.');
  });

  it('says to wait when the login is throttled, and keeps the seconds', () => {
    expect(loginErrorText({ message: 'Too many tries. Wait 42s.', code: 'login_throttled' }, true)).toContain('42');
  });

  it('says the account is stopped for a deactivated account', () => {
    expect(loginErrorText({ message: 'This account is not usable.', code: 'account_deactivated' }, true)).toContain('موقوف');
  });
});
