import { describe, expect, it } from 'vitest';
import { HASH_PAGES, hashForPage, pageFromHash } from '@/shared/lib/routeHash';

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
