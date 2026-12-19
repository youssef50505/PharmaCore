import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { NotificationsPage } from '@/modules/notifications/pages/NotificationsPage';
import { json } from '@/test/helpers';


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
    expect(await screen.findByText('لا توجد تنبيهات دلوقتي، كله تمام')).toBeInTheDocument();
  });

  it('shows a skeleton first, then an Arabic error with retry when loading fails', async () => {
    setup(() => json(500, { detail: 'boom' }));
    expect(screen.getByRole('status', { name: 'جاري تحميل التنبيهات' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('مقدرناش نحمّل التنبيهات')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'إعادة المحاولة' })).toBeInTheDocument();
  });
});


const mk = (id: number, category: string, severity: string, is_read: boolean, title: string) => ({
  id, title_en: title, title_ar: title, message_en: 'm', message_ar: 'm', category, severity, is_read,
  branch_id: 1, created_at: new Date().toISOString(),
});

function setupList(list: any[], calls: string[]) {
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    const method = init?.method || 'GET';
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/notifications/preferences')) return Promise.resolve(json(200, { muted: [], categories: [] }));
    if (url.includes('/api/notifications') && method === 'POST') {
      calls.push(`${method} ${url}`);
      if (url.includes('read-all')) list.forEach((n) => (n.is_read = true));
      return Promise.resolve(json(200, { status: 'ok' }));
    }
    if (url.includes('/api/notifications')) return Promise.resolve(json(200, list));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  render(<AppProvider><NotificationsPage /></AppProvider>);
}

describe('NotificationsPage actions (Arabic)', () => {
  beforeEach(() => localStorage.clear());

  it('filters by unread and shows a dedicated empty state', async () => {
    setupList([mk(1, 'low_stock', 'warning', true, 'نقص أ')], []);
    await screen.findByText('نقص أ');
    fireEvent.click(screen.getByRole('button', { name: 'غير المقروء' }));
    expect(screen.getByRole('button', { name: 'غير المقروء' })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByText('لا توجد تنبيهات غير مقروءة، كله تمام')).toBeInTheDocument();
  });

  it('filters by type and by needs-attention', async () => {
    setupList([mk(1, 'low_stock', 'warning', false, 'نقص أ'), mk(2, 'backup', 'info', false, 'نسخة ب')], []);
    await screen.findByText('نقص أ');
    fireEvent.click(screen.getByRole('button', { name: 'محتاج متابعة' }));
    expect(screen.queryByText('نسخة ب')).not.toBeInTheDocument();
    expect(screen.getByText('نقص أ')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'الكل' }));
    fireEvent.change(screen.getByLabelText('النوع'), { target: { value: 'backup' } });
    expect(screen.queryByText('نقص أ')).not.toBeInTheDocument();
    expect(screen.getByText('نسخة ب')).toBeInTheDocument();
  });

  it('mark all read posts once, confirms in Arabic and disables the button', async () => {
    const calls: string[] = [];
    setupList([mk(1, 'low_stock', 'warning', false, 'نقص أ'), mk(2, 'backup', 'info', false, 'نسخة ب')], calls);
    const btn = await screen.findByRole('button', { name: /تحديد الكل كمقروء/ });
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    await waitFor(() => expect(calls.filter((c) => c.includes('read-all'))).toHaveLength(1));
    expect(await screen.findByText('تم تحديد كل التنبيهات كمقروءة')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: /تحديد الكل كمقروء/ })).toBeDisabled());
  });

  it('mark read on one alert posts to its id', async () => {
    const calls: string[] = [];
    setupList([mk(7, 'low_stock', 'warning', false, 'نقص أ')], calls);
    fireEvent.click(await screen.findByRole('button', { name: 'مقروء' }));
    await waitFor(() => expect(calls.some((c) => c.includes('/api/notifications/7/read'))).toBe(true));
  });

  it('shows relative times and counts with Arabic-Indic digits', async () => {
    const old = { ...mk(1, 'low_stock', 'warning', false, 'نقص أ'), created_at: new Date(Date.now() - 45 * 60000).toISOString() };
    setupList([old, mk(2, 'low_stock', 'info', true, 'مقروء ب')], []);
    await screen.findByText('نقص أ');
    const strip = (x: string) => x.replace(/[\u200E\u200F]/g, '');
    expect(strip(screen.getByText(/^من /).textContent || '')).toContain('من ٤٥ دقيقة');
    expect(strip(screen.getByText(/غير مقروء$/).textContent || '')).toContain('١ غير مقروء');
    expect(strip(screen.getByText(/^\(٢\)$/).textContent || '')).toBe('(٢)');
  });
});
