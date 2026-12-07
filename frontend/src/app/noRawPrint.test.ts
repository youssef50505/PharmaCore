import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const walk = (d: string): string[] => readdirSync(d).flatMap((f) => {
  const p = join(d, f);
  return statSync(p).isDirectory() ? walk(p) : [p];
});

describe('print guard', () => {
  it('only shared/lib/print.ts calls window.print()', () => {
    const scanned = walk('src')
      .filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f));
    // a guard that scanned nothing proves nothing: the walk root is relative to the working directory
    expect(scanned.length).toBeGreaterThanOrEqual(150);
    const offenders = scanned
      .filter((f) => !f.replace(/\\/g, '/').endsWith('shared/lib/print.ts'))
      .filter((f) => /window\.print\(\)/.test(readFileSync(f, 'utf8')));
    expect(offenders).toEqual([]);
  });
});
