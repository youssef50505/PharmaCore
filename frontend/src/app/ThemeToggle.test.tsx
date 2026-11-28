import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { Layout } from '@/app/Layout';
import { LoginView } from '@/modules/auth/components/LoginView';
import { ErrorBoundary } from '@/app/ErrorBoundary';
import { json } from '@/test/helpers';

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

function stubAuthenticatedFetch() {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN_USER));
      if (url.includes('/api/branches')) return Promise.resolve(json(200, []));
      if (url.includes('/api/notifications')) return Promise.resolve(json(200, []));
      return Promise.resolve(json(200, []));
    })
  );
}

describe('ThemeToggle & Dark Mode', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    document.documentElement.classList.remove('dark');
    document.documentElement.style.colorScheme = '';
  });

  it('defaults to light theme without the dark class', async () => {
    stubAuthenticatedFetch();
    localStorage.setItem('pharmacore_token', 'tok');
    render(
      <AppProvider>
        <Layout>
          <div>dashboard body</div>
        </Layout>
      </AppProvider>
    );

    await screen.findByText('dashboard body');
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(document.documentElement.style.colorScheme).toBe('light');
    expect(localStorage.getItem('pharmacore_theme')).toBeNull();
  });

  it('toggles dark mode on documentElement and persists pharmacore_theme in Layout', async () => {
    const user = userEvent.setup();
    stubAuthenticatedFetch();
    localStorage.setItem('pharmacore_token', 'tok');
    render(
      <AppProvider>
        <Layout>
          <div>dashboard body</div>
        </Layout>
      </AppProvider>
    );

    await screen.findByText('dashboard body');
    const toggle = screen.getByRole('button', { name: /dark mode|الوضع الليلي/i });
    await user.click(toggle);

    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(document.documentElement.style.colorScheme).toBe('dark');
    expect(localStorage.getItem('pharmacore_theme')).toBe('dark');

    const lightToggle = screen.getByRole('button', { name: /light mode|الوضع النهاري/i });
    await user.click(lightToggle);

    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(document.documentElement.style.colorScheme).toBe('light');
    expect(localStorage.getItem('pharmacore_theme')).toBe('light');
  });

  it('toggles dark mode and persists preference from LoginView', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn());
    render(
      <AppProvider>
        <LoginView demoMode={false} />
      </AppProvider>
    );

    expect(document.documentElement.classList.contains('dark')).toBe(false);
    const toggle = screen.getByRole('button', { name: /dark mode|الوضع الليلي/i });
    await user.click(toggle);

    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(localStorage.getItem('pharmacore_theme')).toBe('dark');
  });
});

describe('ErrorBoundary', () => {
  it('renders fallback UI with reload button when a child throws', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const BrokenChild: React.FC = () => {
      throw new Error('Unexpected clinical render crash');
    };

    localStorage.setItem('pharmacore_lang', 'en');
    render(
      <ErrorBoundary>
        <BrokenChild />
      </ErrorBoundary>
    );

    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(screen.getByText(/Something went wrong/i)).toBeInTheDocument();
    expect(screen.getByText(/Unexpected clinical render crash/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Reload App/i })).toBeInTheDocument();

    spy.mockRestore();
  });
});
