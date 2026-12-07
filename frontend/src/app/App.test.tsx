// The demo-account tiles on the login page are a demo convenience. On a real pharmacy
// install they must NEVER render unless the server explicitly says demo mode is on:
// showing admin/admin123 because the state call failed is a security hole (fail-open).
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import App from '@/app/App';
import { CLIENT_VERSION } from '@/shared/api/serverVersion';

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function mockFetch(setupState: () => Promise<Response>) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    // the release gate asks the server which build it is before anything renders
    if (url.includes('/api/health')) return Promise.resolve(jsonResponse(200, { status: 'ok', version: CLIENT_VERSION }));
    if (url.includes('/api/auth/me')) return Promise.resolve(jsonResponse(401, {}));
    if (url.includes('/api/setup/state')) return setupState();
    return Promise.resolve(jsonResponse(200, {}));
  }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('login demo tiles (fail-closed)', () => {
  it('hides the demo tiles when the setup-state call fails', async () => {
    mockFetch(() => Promise.reject(new Error('network down')));
    render(<App />);
    await waitFor(() => expect(screen.getByLabelText(/اسم المستخدم|username/i)).toBeInTheDocument());
    expect(screen.queryByText(/تجريبية|Quick Demo Roles/)).not.toBeInTheDocument();
    expect((screen.getByLabelText(/اسم المستخدم|username/i) as HTMLInputElement).value).toBe('');
  });

  it('hides the demo tiles when the server says demo mode is off', async () => {
    mockFetch(() => Promise.resolve(jsonResponse(200, { needs_setup: false, demo_mode: false })));
    render(<App />);
    await waitFor(() => expect(screen.getByLabelText(/اسم المستخدم|username/i)).toBeInTheDocument());
    expect(screen.queryByText(/تجريبية|Quick Demo Roles/)).not.toBeInTheDocument();
  });

  it('shows the demo tiles only when the server explicitly says demo mode is on', async () => {
    mockFetch(() => Promise.resolve(jsonResponse(200, { needs_setup: false, demo_mode: true })));
    render(<App />);
    await waitFor(() => expect(screen.getByText(/تجريبية|Quick Demo Roles/)).toBeInTheDocument());
  });
});
