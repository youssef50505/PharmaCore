import { describe, expect, it } from 'vitest';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

// UI code must format dates and numbers through i18n (formatDate / formatNum / formatPct): a bare toLocale*String()
// uses the browser locale, so the Arabic UI shows Western digits and mixed date orders.
const srcRoot = join(__dirname, '..');

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    return e.isDirectory() ? walk(p) : [p];
  });
}

describe('modules and shared UI use the shared formatters', () => {
  const files = [...walk(join(srcRoot, 'modules')), ...walk(join(srcRoot, 'shared'))]
    .filter((f) => f.endsWith('.tsx') && !f.includes('.test.'))
    .map((f) => f.slice(srcRoot.length + 1).split('\\').join('/'));
  it('scans a non-trivial set of files', () => {
    expect(files.length).toBeGreaterThanOrEqual(40);
  });
  it.each(files)('%s has no bare toLocale*String()', (f) => {
    const src = readFileSync(join(srcRoot, f), 'utf8');
    const hits = src.split('\n').map((l, i) => ({ l, n: i + 1 })).filter(({ l }) => /\.toLocale(Date|Time)?String\(\s*\)/.test(l));
    expect(hits.map((h) => `${f}:${h.n}`)).toEqual([]);
  });
});
