import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { OwnerDigestPage } from '@/modules/dashboard/pages/OwnerDigestPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };

describe('OwnerDigestPage request cancellation', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('aborts the digest request when the screen is left, so a late answer cannot overwrite newer data', async () => {
    let signal: AbortSignal | undefined;
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/kpi/owner-digest')) { signal = o?.signal as AbortSignal; return new Promise(() => {}); }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      return Promise.resolve(json(200, []));
    }));
    const { unmount } = render(<AppProvider><OwnerDigestPage /></AppProvider>);
    await waitFor(() => expect(signal).toBeTruthy());
    expect(signal!.aborted).toBe(false);
    unmount();
    expect(signal!.aborted).toBe(true);
  });
});
