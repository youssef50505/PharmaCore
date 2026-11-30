import { describe, expect, it } from 'vitest';
import { formatChartLabel } from '../pages/DashboardPage';

describe('formatChartLabel', () => {
  it('localizes a day bucket label', () => {
    expect(formatChartLabel('Nov 17', 'en')).toBe('Nov 17');
    const ar = formatChartLabel('Nov 17', 'ar');
    expect(ar).not.toMatch(/Nov/);
    expect(ar).toContain('١٧');
  });
  it('does not roll February 29 into March', () => {
    expect(formatChartLabel('Feb 29', 'ar')).toContain('٢٩');
  });
  it('localizes a month bucket label', () => {
    expect(formatChartLabel('Nov 2026', 'ar')).not.toMatch(/Nov|2026/);
    expect(formatChartLabel('Nov 2026', 'en')).toContain('2026');
  });
  it('passes through anything it does not recognize', () => {
    expect(formatChartLabel('', 'ar')).toBe('');
    expect(formatChartLabel('W12', 'en')).toBe('W12');
    expect(formatChartLabel('Foo 99', 'ar')).toBe('Foo 99');
  });
});
