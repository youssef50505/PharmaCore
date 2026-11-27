import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { localIsoDate, localIsoMonth } from '@/shared/i18n/localDate';

describe('localDate', () => {
  it('uses the local calendar day, not the UTC one (Cairo is UTC+2/+3, so 00:30 local is still yesterday in UTC)', () => {
    const justAfterMidnight = new Date(2026, 6, 1, 0, 30, 0); // local time
    expect(localIsoDate(justAfterMidnight)).toBe('2026-07-01');
    expect(localIsoMonth(justAfterMidnight)).toBe('2026-07');
    expect(localIsoDate(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05');
  });

  it('pads single digit months and days', () => {
    expect(localIsoDate(new Date(2026, 2, 3, 12))).toBe('2026-03-03');
  });

  it.each(['reports/ReportsPage', 'hr/AdvancesPage', 'hr/EmployeesPage', 'hr/HoursPage', 'catalog/MedicinesPage', 'purchasing/SuppliersPage'])('%s never builds a calendar date from toISOString (UTC day bug)', (page) => {
    const [mod, name] = page.split('/');
    const src = readFileSync(join(process.cwd(), `src/modules/${mod}/pages/${name}.tsx`), 'utf8');
    expect(src).not.toMatch(/toISOString\(\)\.slice/);
  });
});
