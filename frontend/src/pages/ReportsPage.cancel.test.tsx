import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { ReportsPage } from './ReportsPage';

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

describe('ReportsPage request cancellation', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('aborts the analytics request when the screen is left, so a late answer cannot overwrite newer data', async () => {
    const signals: Record<string, AbortSignal | undefined> = {};
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/reports/analytics')) {
        signals.analytics = o?.signal as AbortSignal;
        return new Promise(() => {}); // never answers
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      return Promise.resolve(json(200, []));
    }));
    const { unmount } = render(<AppProvider><ReportsPage /></AppProvider>);
    await waitFor(() => expect(signals.analytics).toBeTruthy());
    expect(signals.analytics!.aborted).toBe(false);
    unmount();
    expect(signals.analytics!.aborted).toBe(true);
  });
});
