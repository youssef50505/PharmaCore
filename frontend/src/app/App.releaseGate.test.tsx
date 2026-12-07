// The whole app, not the gate on its own: a till pointed at another build must not open at all. Before the gate
// existed this test failed - the app opened normally and the first sale was what discovered the mismatch.
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import App from '@/app/App';

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('a till pointed at another build', () => {
  it('refuses to open', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (String(url).includes('/api/health')) return Promise.resolve(json(200, { status: 'ok', version: '9.9.9' }));
      if (String(url).includes('/api/auth/me')) return Promise.resolve(json(401, {}));
      if (String(url).includes('/api/setup/state')) return Promise.resolve(json(200, { needs_setup: false, demo_mode: false }));
      return Promise.resolve(json(200, {}));
    }));
    render(<App />);
    await waitFor(() => expect(screen.getByTestId('version-blocked')).toBeInTheDocument());
  });
});
