import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SettingsPage } from '@/modules/platform/pages/SettingsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['settings'] } };

describe('SettingsPage delivery drivers', () => {
  let fn: ReturnType<typeof vi.fn>;
  const posts = () => fn.mock.calls.filter((c: any[]) => String(c[0]).includes('/api/drivers') && !String(c[0]).endsWith('/sync') && c[1]?.method === 'POST');
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    fn = vi.fn((url: string, init?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, {}));
      if (url.includes('/api/drivers') && !url.endsWith('/sync') && init?.method === 'POST') return new Promise((r) => setTimeout(() => r(json(200, {})), 50));
      return Promise.resolve(json(200, url.includes('/api/security/role-matrix') ? { roles: {}, capabilities: [] } : []));
    });
    vi.stubGlobal('fetch', fn);
  });

  it('a double Enter adds the driver once', async () => {
    const user = userEvent.setup();
    render(<AppProvider><SettingsPage /></AppProvider>);
    await user.type(await screen.findByLabelText('اسم السائق'), 'Ali{Enter}{Enter}');
    await waitFor(() => expect(posts()).toHaveLength(1));
  });

  it('does not add a driver whose name is only spaces', async () => {
    const user = userEvent.setup();
    render(<AppProvider><SettingsPage /></AppProvider>);
    await user.type(await screen.findByLabelText('اسم السائق'), '   {Enter}');
    await new Promise((r) => setTimeout(r, 100));
    expect(posts()).toHaveLength(0);
  });
});
