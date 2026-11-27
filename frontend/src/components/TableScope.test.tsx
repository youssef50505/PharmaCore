import { describe, expect, it } from 'vitest';
import fs from 'node:fs';

describe('table headers declare scope', () => {
  it.each(['../pages/FinancePage.tsx', '../pages/HoursPage.tsx', '../pages/ReportsPage.tsx', './SessionHoursPanel.tsx'])('%s', (f) => {
    const src = fs.readFileSync(new URL(f, import.meta.url), 'utf8');
    const bare = src.match(/<th(?![a-z])(?![^>]*scope=)/g) || [];
    expect(bare.length).toBe(0);
  });
});
