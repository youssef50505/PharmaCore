import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import App from '@/app/App';

/**
 * A lost connection is not a lost session.
 *
 * The boot call `/api/auth/me` answers two different things with one failure shape: "your session is over" (401) and
 * "the server is not there" (no answer at all). Treating the second as the first signs a cashier out mid-shift, and
 * the screen they land on looks exactly like being removed from the system.
 */
const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'token-kept');
  localStorage.setItem('pharmacore_lang', 'ar');
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('boot with the server unreachable', () => {
  it('keeps the session and says the server is not answering', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes('/api/setup/state')) return ok({ needs_setup: false, demo_mode: false });
      throw new TypeError('Failed to fetch');
    }));

    render(<App />);

    const banner = await screen.findByTestId('server-unreachable-banner');
    expect(banner.textContent).toContain('السيرفر مش بيردّ');
    expect(screen.getByTestId('server-unreachable-retry')).toBeInTheDocument();
    // the session survives: a network drop must not look like a sign-out
    expect(localStorage.getItem('pharmacore_token')).toBe('token-kept');
  });

  it('still signs the person out when the server says the session is over', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes('/api/setup/state')) return ok({ needs_setup: false, demo_mode: false });
      return new Response(JSON.stringify({ detail: 'expired' }), { status: 401, headers: { 'content-type': 'application/json' } });
    }));

    render(<App />);

    await waitFor(() => expect(screen.queryByTestId('server-unreachable-banner')).toBeNull());
    await waitFor(() => expect(localStorage.getItem('pharmacore_token')).toBeNull());
  });
});
