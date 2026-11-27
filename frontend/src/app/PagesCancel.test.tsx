import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { NotificationsPage } from '@/modules/notifications/pages/NotificationsPage';
import { SettingsPage } from '@/modules/platform/pages/SettingsPage';
import { FinancePage } from '@/modules/finance/pages/FinancePage';
import { ShiftsPage } from '@/modules/shifts/pages/ShiftsPage';
import { RotaPage } from '@/modules/hr/pages/RotaPage';
import { AdvancesPage } from '@/modules/hr/pages/AdvancesPage';
import { json } from '@/test/helpers';

const ADMIN = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
  permissions: { pages: ['finance', 'shifts', 'settings', 'notifications', 'rota', 'advances'], view_staff: true, close_shift: true },
};

const PAGES: [string, React.FC, string][] = [
  ['Notifications', NotificationsPage, '/api/notifications'],
  ['Settings', SettingsPage, '/api/settings'],
  ['Finance', FinancePage, '/api/finance/summary'],
  ['Shifts', ShiftsPage, '/api/shifts'],
  ['Rota', RotaPage, '/api/rota'],
  ['Advances', AdvancesPage, '/api/advances'],
];

describe('screens cancel their requests when left', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it.each(PAGES)('%s', async (_name, Page, marker) => {
    const signals: { url: string; signal?: AbortSignal }[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/branches') ) return Promise.resolve(json(200, []));
      if (url.startsWith('/api/')) { signals.push({ url, signal: o?.signal as AbortSignal }); return new Promise(() => {}); }
      return Promise.resolve(json(200, []));
    }));
    const { unmount } = render(<AppProvider><Page /></AppProvider>);
    await waitFor(() => expect(signals.some((s) => s.url.startsWith(marker))).toBe(true));
    await new Promise((r) => setTimeout(r, 50));
    unmount();
    // AppContext's global unread-count refresh is shared app state, not this screen's request.
    const live = signals.filter((s) => !s.signal?.aborted && !s.url.includes('unread_only=true')).map((s) => s.url);
    expect(live).toEqual([]);
  });
});
