import { describe, expect, it } from 'vitest';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

// Pages must format dates and numbers through i18n (formatDate / formatNum / formatPct): a bare toLocale*String()
// uses the browser locale, so the Arabic UI shows Western digits and mixed date orders.
describe('pages use the shared formatters', () => {
  const dir = __dirname;
  const files = readdirSync(dir).filter((f) => f.endsWith('.tsx') && !f.includes('.test.'));
  it.each(files)('%s has no bare toLocale*String()', (f) => {
    const src = readFileSync(join(dir, f), 'utf8');
    const hits = src.split('\n').map((l, i) => ({ l, n: i + 1 })).filter(({ l }) => /\.toLocale(Date|Time)?String\(\s*\)/.test(l));
    expect(hits.map((h) => `${f}:${h.n}`)).toEqual([]);
  });
});
