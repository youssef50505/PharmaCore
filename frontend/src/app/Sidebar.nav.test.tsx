import { describe, expect, it } from 'vitest';
import { NAV_GROUPS, NAV_ITEMS } from '@/app/Sidebar';

describe('sidebar navigation groups', () => {
  it('keeps insurance accounts in the first group so they stay above the fold', () => {
    const first = NAV_GROUPS[0];
    expect(first.id).toBe('daily');
    expect(first.items.map((i) => i.id)).toContain('insurance');
  });

  it('lists every page exactly once and gives each group a unique id', () => {
    const pageIds = NAV_ITEMS.map((i) => i.id);
    expect(new Set(pageIds).size).toBe(pageIds.length);
    const groupIds = NAV_GROUPS.map((g) => g.id);
    expect(new Set(groupIds).size).toBe(groupIds.length);
  });

  it('groups the daily operations before the finance and stock sections', () => {
    expect(NAV_GROUPS.map((g) => g.id)).toEqual(['daily', 'pharmacy', 'insights', 'team', 'system']);
  });
});
