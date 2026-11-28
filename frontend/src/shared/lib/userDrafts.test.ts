import { beforeEach, describe, expect, it } from 'vitest';
import { restoreDrafts, stashDrafts } from '@/shared/lib/userDrafts';

const TABS = 'pharmacore_pos_tabs_v2';

describe('per-user POS drafts', () => {
  beforeEach(() => localStorage.clear());

  it('keeps each user cart separate across a switch and back', () => {
    localStorage.setItem(TABS, '{"a":1}');
    stashDrafts(1);
    expect(localStorage.getItem(TABS)).toBeNull();
    restoreDrafts(2);
    expect(localStorage.getItem(TABS)).toBeNull(); // user 2 starts clean
    localStorage.setItem(TABS, '{"b":2}');
    stashDrafts(2);
    restoreDrafts(1);
    expect(localStorage.getItem(TABS)).toBe('{"a":1}');
    stashDrafts(1);
    restoreDrafts(2);
    expect(localStorage.getItem(TABS)).toBe('{"b":2}');
  });

  it('logout stash leaves nothing for the next sign-in', () => {
    localStorage.setItem('pharmacore_held_carts', '[1]');
    stashDrafts(5);
    restoreDrafts(null);
    expect(localStorage.getItem('pharmacore_held_carts')).toBeNull();
    restoreDrafts(5);
    expect(localStorage.getItem('pharmacore_held_carts')).toBe('[1]');
  });
});
