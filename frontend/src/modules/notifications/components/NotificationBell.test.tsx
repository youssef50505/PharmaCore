import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { NotificationBell } from '@/modules/notifications/components/NotificationBell';

const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const ALERTS = [
  { id: 5, title_en: 'Low stock alert: Maadi', title_ar: 'تنبيه نواقص: المعادي', message_en: '2 medicines low', message_ar: 'صنفين ناقصين', category: 'low_stock', severity: 'warning', is_read: false, created_at: '2026-11-27T01:00:00' },
];

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
}

describe('NotificationBell', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows the latest unread alerts and marks one read when opened', async () => {
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      calls.push(`${init?.method || 'GET'} ${url}`);
      if (url.includes('/api/auth/me')) return Promise.resolve(json(USER));
      if (url.includes('/api/branches')) return Promise.resolve(json([]));
      if (url.includes('/api/notifications/5/read')) return Promise.resolve(json({ status: 'ok' }));
      if (url.includes('/api/notifications')) return Promise.resolve(json(ALERTS));
      return Promise.resolve(json([]));
    }));
    const user = userEvent.setup();
    render(<AppProvider><NotificationBell /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: 'التنبيهات' }));
    const item = await screen.findByText('تنبيه نواقص: المعادي');
    expect(screen.getByText('عرض كل التنبيهات')).toBeInTheDocument();
    await user.click(item);
    expect(calls.some((c) => c.startsWith('POST') && c.includes('/api/notifications/5/read'))).toBe(true);
  });

  it('closes the dropdown with Escape', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(USER));
      if (url.includes('/api/notifications')) return Promise.resolve(json(ALERTS));
      return Promise.resolve(json([]));
    }));
    const user = userEvent.setup();
    render(<AppProvider><NotificationBell /></AppProvider>);
    await user.click(await screen.findByRole('button', { name: 'التنبيهات' }));
    expect(await screen.findByText('عرض كل التنبيهات')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByText('عرض كل التنبيهات')).toBeNull();
  });

  it('shows the unread badge with Arabic-Indic digits', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(USER));
      if (url.includes('/api/notifications')) return Promise.resolve(json(ALERTS));
      return Promise.resolve(json([]));
    }));
    render(<AppProvider><NotificationBell /></AppProvider>);
    await screen.findByRole('button', { name: 'التنبيهات' });
    const bell = await screen.findByRole('button', { name: 'التنبيهات' });
    const badges = await screen.findAllByText((_, el) => (el?.textContent || '').replace(/[\u200E\u200F]/g, '') === '١' && el?.tagName === 'SPAN');
    expect(badges.length).toBeGreaterThan(0);
    expect(bell).toBeInTheDocument();
  });
});
