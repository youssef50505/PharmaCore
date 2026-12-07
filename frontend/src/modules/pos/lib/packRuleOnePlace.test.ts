import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * A box holds `posMath.tabsPerBox(med)` tablets - never a hand-written product of the two pack columns.
 *
 * This is the frontend half of the rule the backend already guards in
 * `backend/tests/test_pack_size_expr_one_place.py` (#2097). The Python half covers `app/`; nothing covered `src/`,
 * and the rule had been retyped three times there: the return screen's tablet price, the repeat-last-purchase cart
 * builder, and the line-price stub in `test/helpers.ts`.
 *
 * A retyped copy fails nothing. It agrees with the original until one of them is edited, and then the difference
 * lands in piastres on a refund, or in the box/strip split of a repeated invoice. So the scan looks for both shapes
 * a copy takes: the column names in a product, and the local-variable product (`tps * spb`) that names them only
 * through variables - the same second shape the backend scan had to learn.
 *
 * `KNOWN_COPIES` is a debt list, not an allowlist: a NEW copy fails this test, and an entry that is gone only warns.
 * A guard that goes red when someone pays the debt is a guard that gets deleted a week later (#2107).
 *
 * The scan covers everything under `src/` that the app runs, plus the shared fixtures in `src/test/` - that is where
 * the line-price copy lived. It skips `*.test.ts(x)`, because a test that asserts *about* the rule has to name the
 * two columns, and the backend guard draws the same line by scanning `app/` only. So the guard is green whichever of
 * the open pack patches lands first, and the debt list is the only thing that needs to keep up.
 */

const PACK_PRODUCT =
  /strips_per_box[^\n;]{0,60}\*[^\n;]{0,60}tablets_per_strip|tablets_per_strip[^\n;]{0,60}\*[^\n;]{0,60}strips_per_box/;
const LOCAL_PRODUCT = /\bspb\b[^\n;]{0,40}\*[^\n;]{0,40}\btps\b|\btps\b[^\n;]{0,40}\*[^\n;]{0,40}\bspb\b/;

const CANONICAL = 'modules/pos/lib/posMath.ts';

/** Files that still carry a hand-written copy. Each one is a debt with its own patch; delete the entry when it lands. */
const KNOWN_COPIES: Record<string, string> = {
  // fixed by fix/return-invoice-tabs-per-box (the tablet price calls tabsPerBox); this entry goes away with it
  'modules/pos/components/ReturnInvoice.tsx': 'tablet price divided by a local tpb()',
};

const walk = (d: string): string[] => readdirSync(d).flatMap((f) => {
  const p = join(d, f);
  return statSync(p).isDirectory() ? walk(p) : [p];
});

describe('pack rule: one place', () => {
  it('no surface multiplies the two pack columns itself', () => {
    const scanned = walk('src').filter((f) => /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f));
    // a scan that walked nothing would pass this test and prove nothing
    expect(scanned.length).toBeGreaterThanOrEqual(150);
    // and a scan whose "one place" is gone would pass it just as wrongly
    expect(readFileSync(`src/${CANONICAL}`, 'utf8')).toMatch(/export const tabsPerBox = /);

    const rel = (f: string) => f.replace(/\\/g, '/').replace(/^src\//, '');
    const found: { file: string; line: number }[] = [];
    for (const f of scanned) {
      const file = rel(f);
      if (file === CANONICAL) continue;
      readFileSync(f, 'utf8').split('\n').forEach((line, i) => {
        if (PACK_PRODUCT.test(line) || LOCAL_PRODUCT.test(line)) found.push({ file, line: i + 1 });
      });
    }

    const files = [...new Set(found.map((f) => f.file))].sort();
    const added = files.filter((f) => !(f in KNOWN_COPIES));
    const stale = Object.keys(KNOWN_COPIES).filter((f) => !files.includes(f));
    if (stale.length) {
      console.warn(
        `the pack-rule debt list has ${stale.length} entries that are gone, remove them: ${stale.join(', ')}`,
      );
    }

    // name the file and the line, so the fix is obvious from the failure
    expect(added.map((f) => `${f}:${found.filter((x) => x.file === f).map((x) => x.line).join(',')}`)).toEqual([]);
  });
});
