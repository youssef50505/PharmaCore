import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { OnNowPanel } from './OnNowPanel';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

const USER = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: {},
};

function setup(onNow: unknown) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/attendance/on-now')) return Promise.resolve(json(200, onNow));
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><OnNowPanel /></AppProvider>);
}

describe('OnNowPanel', () => {
  it('lists who is working now with minutes and a manual flag', async () => {
    setup({
      mode: true, count: 2, server_time: '2026-11-27T10:00:00',
      on_now: [
        { user_id: 3, name_ar: 'أحمد الكاشير', name_en: 'Ahmed', role: 'cashier', source: 'session', session_id: 5, device_id: 'pc1', started_at: '2026-11-27T08:30:00', last_activity_at: '2026-11-27T09:59:00', minutes_so_far: 90, idle_minutes: 1 },
        { user_id: 4, name_ar: 'منى الصيدلانية', name_en: 'Mona', role: 'pharmacist', source: 'manual', session_id: null, device_id: null, started_at: '2026-11-27T09:30:00', last_activity_at: null, minutes_so_far: 30, idle_minutes: null },
      ],
    });
    await waitFor(() => expect(screen.getByText(/الكاشير|Ahmed/)).toBeInTheDocument());
    expect(screen.getByText(/1:30|1h 30m|1س 30د|١س ٣٠د/)).toBeInTheDocument();
    expect(screen.getByText(/يدوي|manual/i)).toBeInTheDocument();
  });

  it('shows an empty state when nobody is on', async () => {
    setup({ mode: true, count: 0, on_now: [], server_time: '2026-11-27T10:00:00' });
    await waitFor(() => expect(screen.getByText(/مفيش حد|Nobody/)).toBeInTheDocument());
  });
});
