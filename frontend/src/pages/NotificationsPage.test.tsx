import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { NotificationsPage } from './NotificationsPage';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

const user = {
  id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['notifications'] },
};

function setup(notifications: () => Response) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/notifications')) return Promise.resolve(notifications());
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  render(<AppProvider><NotificationsPage /></AppProvider>);
}

describe('NotificationsPage states (Arabic)', () => {
  beforeEach(() => localStorage.clear());

  it('shows the empty state in Arabic', async () => {
    setup(() => json(200, []));
    expect(await screen.findByText('مفيش تنبيهات دلوقتي، كله تمام')).toBeInTheDocument();
  });

  it('shows a skeleton first, then an Arabic error with retry when loading fails', async () => {
    setup(() => json(500, { detail: 'boom' }));
    expect(screen.getByRole('status', { name: 'جاري تحميل التنبيهات' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('مقدرناش نحمّل التنبيهات')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'إعادة المحاولة' })).toBeInTheDocument();
  });
});
