/**
 * The return screen must not carry its own copy of how many tablets a box holds (#1930).
 *
 * ReturnInvoice.tsx had `Math.max(1, (strips_per_box || 1) * (tablets_per_strip || 1))` inline while the till used
 * posMath.tabsPerBox. Two copies of a money rule drift: the refund a pharmacist is shown and the stock the till
 * counted would stop agreeing, and the difference lands in piastres.
 *
 * The behaviour itself is pinned in posMath.test.ts (including the empty/zero row); this test pins the screen to
 * the shared function, so a future edit cannot quietly bring the second copy back.
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, 'ReturnInvoice.tsx'), 'utf8');

describe('ReturnInvoice uses the one tablets-per-box rule', () => {
  it('imports tabsPerBox from posMath', () => {
    expect(source).toMatch(/import \{ tabsPerBox \} from '@\/modules\/pos\/lib\/posMath';/);
  });

  it('asks it for the tablet price instead of dividing by its own arithmetic', () => {
    expect(source).toContain('tabsPerBox(m)');
  });

  it('keeps no second copy of the rule', () => {
    // the old inline copy multiplied the two pack fields together; stripsOf() (strips per box) is a different
    // question and stays where it is
    expect(source).not.toContain('tablets_per_strip');
    expect(source).not.toMatch(/strips_per_box[^;]{0,40}\*[^;]{0,20}tablets_per_strip/);
  });
});
