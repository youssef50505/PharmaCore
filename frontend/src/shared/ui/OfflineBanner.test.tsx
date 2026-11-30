import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { OfflineBanner } from '@/shared/ui/OfflineBanner';

function setOnline(value: boolean) {
  Object.defineProperty(window.navigator, 'onLine', { configurable: true, get: () => value });
}

describe('OfflineBanner', () => {
  afterEach(() => { setOnline(true); vi.unstubAllGlobals(); });

  it('is hidden while online and appears and disappears with the network events', () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } }))));
    setOnline(true);
    render(<AppProvider><OfflineBanner /></AppProvider>);
    expect(screen.queryByTestId('offline-banner')).toBeNull();
    act(() => { setOnline(false); window.dispatchEvent(new Event('offline')); });
    expect(screen.getByTestId('offline-banner')).toBeTruthy();
    act(() => { setOnline(true); window.dispatchEvent(new Event('online')); });
    expect(screen.queryByTestId('offline-banner')).toBeNull();
  });

  it('shows at once when the page starts offline', () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } }))));
    setOnline(false);
    render(<AppProvider><OfflineBanner /></AppProvider>);
    expect(screen.getByTestId('offline-banner')).toBeTruthy();
  });
});
