import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { AppProvider, useApp } from './AppContext';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };

const Badge = () => {
  const { unreadNotifications } = useApp();
  return <div data-testid="unread">{unreadNotifications}</div>;
};

function setup(getUnread: () => number) {
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/notifications')) return Promise.resolve(json(200, Array.from({ length: getUnread() }, (_, i) => ({ id: i }))));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><Badge /></AppProvider>);
  return fn;
}

const Who = () => {
  const { user } = useApp();
  return <div data-testid="who">{user ? user.username : 'signed-out'}</div>;
};

// waitFor returns as soon as the condition holds; the ceiling only matters on a loaded machine
// (the full suite runs ~40 jsdom workers), where the default 1s was too tight.
const WAIT = 4000; // below the 5s test timeout

describe('signed out in another tab', () => {
  afterEach(() => localStorage.clear());
  it('drops this tab to the login screen when the token is removed elsewhere', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => Promise.resolve(url.includes('/api/auth/me') ? json(200, USER) : json(200, []))));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><Who /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('who')).toHaveTextContent('admin'), { timeout: WAIT });
    act(() => { window.dispatchEvent(new StorageEvent('storage', { key: 'pharmacore_token', newValue: null })); });
    await waitFor(() => expect(screen.getByTestId('who')).toHaveTextContent('signed-out'), { timeout: WAIT });
  });
});

describe('notification badge freshness', () => {
  afterEach(() => { vi.useRealTimers(); localStorage.clear(); });

  it('refreshes when the tab gets focus again', async () => {
    let n = 1;
    setup(() => n);
    await waitFor(() => expect(screen.getByTestId('unread')).toHaveTextContent('1'), { timeout: WAIT });
    n = 4;
    act(() => { window.dispatchEvent(new Event('focus')); });
    await waitFor(() => expect(screen.getByTestId('unread')).toHaveTextContent('4'), { timeout: WAIT });
  });

  it('refreshes when the tab becomes visible again', async () => {
    let n = 1;
    setup(() => n);
    await waitFor(() => expect(screen.getByTestId('unread')).toHaveTextContent('1'), { timeout: WAIT });
    n = 2;
    act(() => { document.dispatchEvent(new Event('visibilitychange')); });
    await waitFor(() => expect(screen.getByTestId('unread')).toHaveTextContent('2'), { timeout: WAIT });
  });

  it('polls every minute while the tab stays open', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let n = 1;
    setup(() => n);
    await waitFor(() => expect(screen.getByTestId('unread')).toHaveTextContent('1'), { timeout: WAIT });
    n = 3;
    await act(async () => { await vi.advanceTimersByTimeAsync(61_000); });
    await waitFor(() => expect(screen.getByTestId('unread')).toHaveTextContent('3'), { timeout: WAIT });
  });
});
