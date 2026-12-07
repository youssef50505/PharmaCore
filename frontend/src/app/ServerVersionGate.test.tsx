import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ServerVersionGate } from '@/app/ServerVersionGate';
import { apiRequest } from '@/shared/api/api';
import { CLIENT_VERSION, resetGate } from '@/shared/api/serverVersion';

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

/** A fetch that answers /api/health with `health` and records every URL it was asked for. */
function stubFetch(health: () => Promise<Response>) {
  const calls: string[] = [];
  const fn = vi.fn((url: string) => {
    calls.push(String(url));
    if (String(url).includes('/api/health')) return health();
    return Promise.resolve(json(200, {}));
  });
  vi.stubGlobal('fetch', fn);
  return calls;
}

beforeEach(() => resetGate());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  resetGate();
});

describe('the server version gate', () => {
  it('holds the app until the check answers, and never lets a sale out in the meantime', async () => {
    let release!: (r: Response) => void;
    const calls = stubFetch(() => new Promise<Response>((resolve) => { release = resolve; }));

    render(
      <ServerVersionGate>
        <div>الكاشير جاهز</div>
      </ServerVersionGate>,
    );
    expect(screen.getByTestId('version-check')).toBeInTheDocument();
    expect(screen.queryByText('الكاشير جاهز')).not.toBeInTheDocument();

    // the till cannot even reach the sale call while the check runs: the request is refused before fetch
    await expect(apiRequest('/api/sales', { method: 'POST', body: JSON.stringify({}) })).rejects.toThrow(/بنتأكد|Still checking/);
    expect(calls.some((u) => u.includes('/api/sales'))).toBe(false);

    release(json(200, { status: 'ok', version: CLIENT_VERSION }));
    await waitFor(() => expect(screen.getByText('الكاشير جاهز')).toBeInTheDocument());
    expect(calls.filter((u) => u.includes('/api/health')).length).toBe(1);
  });

  it('refuses to open the till on another build and shows both numbers', async () => {
    stubFetch(() => Promise.resolve(json(200, { status: 'ok', version: '9.9.9' })));
    render(
      <ServerVersionGate>
        <div>الكاشير جاهز</div>
      </ServerVersionGate>,
    );
    await waitFor(() => expect(screen.getByTestId('version-blocked')).toBeInTheDocument());
    expect(screen.queryByText('الكاشير جاهز')).not.toBeInTheDocument();
    expect(screen.getByTestId('client-version')).toHaveTextContent(CLIENT_VERSION);
    expect(screen.getByTestId('server-version')).toHaveTextContent('9.9.9');
    await expect(apiRequest('/api/sales', { method: 'POST' })).rejects.toThrow(/9\.9\.9/);
  });

  it('says the server is unreachable in its own words, not as a version mismatch', async () => {
    stubFetch(() => Promise.reject(new Error('network down')));
    render(
      <ServerVersionGate>
        <div>الكاشير جاهز</div>
      </ServerVersionGate>,
    );
    await waitFor(() => expect(screen.getByTestId('version-blocked')).toBeInTheDocument());
    expect(screen.getByText('مش قادر أوصل للسيرفر')).toBeInTheDocument();
    expect(screen.queryByText('إصدار السيرفر مختلف عن البرنامج')).not.toBeInTheDocument();
    expect(screen.getByTestId('client-version')).toHaveTextContent(CLIENT_VERSION);
  });

  it('lets the person try again, and opens when the server has been updated', async () => {
    let answer: 'old' | 'same' = 'old';
    stubFetch(() => Promise.resolve(json(200, { status: 'ok', version: answer === 'old' ? '9.9.9' : CLIENT_VERSION })));
    render(
      <ServerVersionGate>
        <div>الكاشير جاهز</div>
      </ServerVersionGate>,
    );
    await waitFor(() => expect(screen.getByTestId('version-blocked')).toBeInTheDocument());
    answer = 'same';
    await userEvent.click(screen.getByRole('button', { name: 'جرّب تاني' }));
    await waitFor(() => expect(screen.getByText('الكاشير جاهز')).toBeInTheDocument());
  });
});
