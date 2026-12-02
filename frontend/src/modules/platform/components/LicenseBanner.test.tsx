import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { LicenseBanner, licenseNeedsAttention, licenseText } from '@/modules/platform/components/LicenseBanner';

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const base = { writable: true, machine_id: '1A2B-3C4D-5E6F-7A8B', customer: 'P', expires_at: '2027-01-01', days_left: 10, grace_ends_at: '2027-01-15', message: '' };

function mockFetch(role: string, license: unknown, activate?: () => Response) {
  const fn = vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'U', role, branch_id: 1, email: 'a@b.c' }));
    if (url.includes('/api/license/status')) return Promise.resolve(json(200, license));
    if (url.includes('/api/license/activate')) return Promise.resolve(activate ? activate() : json(200, { ...base, state: 'valid' }));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  return fn;
}

describe('LicenseBanner', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('stays silent when licensing is off, healthy, or the answer is not a license', async () => {
    for (const body of [{ ...base, state: 'off' }, { ...base, state: 'valid' }, []]) {
      const fn = mockFetch('admin', body);
      const { unmount } = render(<AppProvider><LicenseBanner /></AppProvider>);
      await waitFor(() => expect(fn.mock.calls.some((c) => String(c[0]).includes('/api/license/status'))).toBe(true));
      expect(screen.queryByTestId('license-banner')).toBeNull();
      unmount();
    }
  });

  it('warns during grace and shows the owner the activate button, not other roles', async () => {
    mockFetch('admin', { ...base, state: 'grace', days_left: -2 });
    const { unmount } = render(<AppProvider><LicenseBanner /></AppProvider>);
    expect(await screen.findByTestId('license-banner')).toHaveTextContent(/expired/i);
    expect(await screen.findByRole('button', { name: /activate license/i })).toBeTruthy();
    unmount();
    mockFetch('assistant', { ...base, state: 'expired', writable: false });
    render(<AppProvider><LicenseBanner /></AppProvider>);
    expect(await screen.findByTestId('license-banner')).toHaveTextContent(/read-only/i);
    expect(screen.queryByRole('button', { name: /activate license/i })).toBeNull();
  });

  it('activation dialog shows the machine code and posts the pasted license', async () => {
    const fn = mockFetch('admin', { ...base, state: 'unlicensed', writable: false });
    render(<AppProvider><LicenseBanner /></AppProvider>);
    await userEvent.click(await screen.findByRole('button', { name: /activate license/i }));
    expect(screen.getByTestId('machine-code')).toHaveTextContent('1A2B-3C4D-5E6F-7A8B');
    const submit = screen.getByRole('button', { name: 'Activate' });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(screen.getByLabelText('License text'));
    await userEvent.paste('{"payload":{},"signature":"x"}');
    await userEvent.click(submit);
    await waitFor(() => {
      const call = fn.mock.calls.find((c) => String(c[0]).includes('/api/license/activate'));
      expect(call).toBeTruthy();
      expect(JSON.parse(String((call![1] as RequestInit).body))).toEqual({ license: '{"payload":{},"signature":"x"}' });
    });
  });

  it('copy covers every state', () => {
    for (const state of ['expiring', 'grace', 'expired', 'unlicensed', 'invalid', 'wrong_machine'] as const) {
      expect(licenseNeedsAttention({ ...base, state })).toBe(true);
      expect(licenseText({ ...base, state }, true)).toMatch(/[\u0600-\u06FF]/);
      expect(licenseText({ ...base, state }, false).length).toBeGreaterThan(10);
    }
  });
});
