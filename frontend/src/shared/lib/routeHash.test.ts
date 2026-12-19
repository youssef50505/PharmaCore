import { describe, expect, it, vi } from 'vitest';
import { HASH_PAGES, clearPageHash, hashForPage, pageFromHash } from '@/shared/lib/routeHash';

describe('pageFromHash', () => {
  it.each([
    ['#/pos', 'pos'],
    ['#pos', 'pos'],
    ['#/POS', 'pos'],
    ['#/hours?tab=payroll', 'hours'],
    ['  #/settings  ', 'settings'],
  ])('reads %s as %s', (hash, expected) => {
    expect(pageFromHash(hash)).toBe(expected);
  });

  it.each(['', '#', '#/', '#/unknown-page', '#/pos/extra'])('falls back to null for %s', (hash) => {
    expect(pageFromHash(hash)).toBeNull();
  });
});

describe('hashForPage', () => {
  it('round-trips every addressable page', () => {
    for (const page of HASH_PAGES) {
      expect(pageFromHash(hashForPage(page))).toBe(page);
    }
  });
});

describe('clearPageHash', () => {
  // Sign-out drops the page from the address bar so the next person on the shared till does not land
  // on the last screen - the open POS cart included - just by reloading or pressing back.
  it('drops the page but keeps the path and query the app was served from', () => {
    window.history.replaceState(null, '', '/app?branch=2#/pos');
    clearPageHash();
    expect(window.location.hash).toBe('');
    expect(window.location.pathname).toBe('/app');
    expect(window.location.search).toBe('?branch=2');
  });

  it('leaves an address that carries no page alone', () => {
    window.history.replaceState(null, '', '/app?branch=2');
    clearPageHash();
    expect(window.location.pathname).toBe('/app');
    expect(window.location.search).toBe('?branch=2');
    expect(window.location.hash).toBe('');
  });

  it('still clears the hash when the browser refuses the history write', () => {
    window.history.replaceState(null, '', '/app#/pos');
    const spy = vi.spyOn(window.history, 'replaceState').mockImplementation(() => { throw new Error('sandboxed webview'); });
    try {
      clearPageHash();
      expect(window.location.hash).toBe('');
    } finally {
      spy.mockRestore();
    }
  });
});
