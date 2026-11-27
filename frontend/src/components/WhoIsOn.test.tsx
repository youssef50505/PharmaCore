import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { WhoIsOn } from './WhoIsOn';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };

describe('WhoIsOn chip', () => {
  it('refreshes at once when sessions change and says "now" instead of 0 minutes', async () => {
    let current = [{ session_id: 1, user_id: 3, name_ar: 'عمر', name_en: 'Omar', role: 'cashier', status: 'open', minutes_so_far: 12 }];
    const fn = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, { shared_device_mode: 'true' }));
      if (url.includes('/api/sessions/current')) return Promise.resolve(json(200, { on_now: current }));
      return Promise.resolve(json(200, {}));
    });
    vi.stubGlobal('fetch', fn);
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><WhoIsOn /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('who-is-on')).toHaveTextContent('Omar'));
    current = [{ session_id: 2, user_id: 4, name_ar: 'منى', name_en: 'Mona', role: 'pharmacist', status: 'open', minutes_so_far: 0 }];
    act(() => { window.dispatchEvent(new Event('pharmacore:sessions-changed')); });
    await waitFor(() => expect(screen.getByTestId('who-is-on')).toHaveTextContent('Mona'));
    expect(screen.getByTestId('who-is-on')).not.toHaveTextContent('Omar');
    expect(screen.getByTestId('who-is-on')).toHaveTextContent(/just now|الآن/);
  });

  it('does not reload on pharmacore:session-locked (its own 401 would re-arm the event forever)', async () => {
    const fn = vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, { shared_device_mode: 'true' }));
      if (url.includes('/api/sessions/current')) return Promise.resolve(json(200, { on_now: [{ session_id: 1, user_id: 3, name_ar: 'عمر', name_en: 'Omar', role: 'cashier', status: 'open', minutes_so_far: 5 }] }));
      return Promise.resolve(json(200, {}));
    });
    vi.stubGlobal('fetch', fn);
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><WhoIsOn /></AppProvider>);
    await waitFor(() => expect(screen.getByTestId('who-is-on')).toHaveTextContent('Omar'));
    const before = fn.mock.calls.filter((c) => String(c[0]).includes('/api/sessions/current')).length;
    act(() => { window.dispatchEvent(new Event('pharmacore:session-locked')); });
    await new Promise((r) => setTimeout(r, 50));
    const after = fn.mock.calls.filter((c) => String(c[0]).includes('/api/sessions/current')).length;
    expect(after).toBe(before);
  });
});
