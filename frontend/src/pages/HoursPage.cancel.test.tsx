import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { HoursPage } from './HoursPage';

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { view_staff: true } };

describe('HoursPage request cancellation', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('aborts the month requests when the screen is left, so a late answer cannot show the wrong month', async () => {
    const sig: Record<string, AbortSignal | undefined> = {};
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/attendance/me')) { sig.me = o?.signal as AbortSignal; return new Promise(() => {}); }
      if (url.includes('/api/attendance/report')) { sig.report = o?.signal as AbortSignal; return new Promise(() => {}); }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      return Promise.resolve(json(200, { on_now: [], shifts: [], days: [], employees: [] }));
    }));
    const { unmount } = render(<AppProvider><HoursPage /></AppProvider>);
    await waitFor(() => expect(sig.me && sig.report).toBeTruthy());
    unmount();
    expect(sig.me!.aborted).toBe(true);
    expect(sig.report!.aborted).toBe(true);
  });
});
