import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { OfflineBanner } from '@/shared/ui/OfflineBanner';

function setOnline(value: boolean) {
  Object.defineProperty(window.navigator, 'onLine', { configurable: true, get: () => value });
}

describe('OfflineBanner', () => {
  afterEach(() => { setOnline(true); vi.unstubAllGlobals(); localStorage.removeItem('pharmacore_lang'); });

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

  // On a LAN terminal the browser's flag answers the wrong question: a pharmacy PC with internet reports "online"
  // while the server beside it is off, and a PC with no uplink reports "offline" while the server is fine. The shell
  // knows the truth and serves it at /_pharmacore/server-state, so when the shell answers, the shell decides.
  it('follows the shell when the server is down, even though this PC still has internet', async () => {
    const sentence = 'السيرفر مش متاح دلوقتي (الجهاز مقفول أو الشبكة مقطوعة). مفيش بيع ولا مرتجع لحد ما يرجع — السلة اللي على الشاشة محفوظة.';
    vi.stubGlobal('fetch', vi.fn((url: string) => Promise.resolve(
      String(url).includes('/_pharmacore/server-state')
        ? new Response(JSON.stringify({ state: 'offline', detail: 'connect ECONNREFUSED', noteAr: sentence, noteEn: 'unreachable' }), { status: 200, headers: { 'content-type': 'application/json' } })
        : new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } }),
    )));
    setOnline(true); // the PC is on the internet: the old banner said nothing at all
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><OfflineBanner /></AppProvider>);
    const banner = await screen.findByTestId('offline-banner');
    expect(banner).toHaveAttribute('data-source', 'shell');
    expect(banner).toHaveAttribute('data-server-state', 'offline');
    expect(banner).toHaveTextContent(sentence);
  });

  it('says nothing when the shell says the server is reachable, even with no internet on this PC', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => Promise.resolve(
      String(url).includes('/_pharmacore/server-state')
        ? new Response(JSON.stringify({ state: 'online', detail: 'ok', noteAr: '', noteEn: '' }), { status: 200, headers: { 'content-type': 'application/json' } })
        : new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } }),
    )));
    setOnline(false); // a LAN with no uplink: the old banner claimed the sale might not be saved
    render(<AppProvider><OfflineBanner /></AppProvider>);
    // give the shell's answer time to arrive before deciding it is absent
    await act(async () => { await Promise.resolve(); });
    await waitFor(() => expect(screen.queryByTestId('offline-banner')).toBeNull());
  });

  it('says the database is the part that is down, in the shell\'s own words', async () => {
    const sentence = 'السيرفر شغال بس قاعدة بياناته مش متاحة. مفيش بيع ولا مرتجع لحد ما ترجع.';
    vi.stubGlobal('fetch', vi.fn((url: string) => Promise.resolve(
      String(url).includes('/_pharmacore/server-state')
        ? new Response(JSON.stringify({ state: 'degraded', detail: 'database unavailable', noteAr: sentence, noteEn: 'database down' }), { status: 200, headers: { 'content-type': 'application/json' } })
        : new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } }),
    )));
    setOnline(true);
    localStorage.setItem('pharmacore_lang', 'ar');
    render(<AppProvider><OfflineBanner /></AppProvider>);
    const banner = await screen.findByTestId('offline-banner');
    expect(banner).toHaveAttribute('data-server-state', 'degraded');
    expect(banner).toHaveTextContent(sentence);
  });
});
