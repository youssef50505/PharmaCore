/**
 * A modal has to be a dialog, and this test is the ratchet that keeps it that way.
 *
 * An overlay is a `fixed inset-0` element; the panel inside it is a dialog when it carries `role="dialog"` itself or
 * renders `DialogBox`, which supplies `role="dialog"`, `aria-modal` and a label. Every other panel is one a keyboard
 * user cannot reach: focus stays behind it and Escape does not close it (#1912).
 *
 * The allowlist below is measured, not trusted: each entry must still be an overlay without a dialog, so removing a
 * name without fixing the file fails this test, and a new modal without dialog semantics fails it too.
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/** Files that still carry an overlay panel without dialog semantics. Shrink this list, never grow it. */
const KNOWN_WITHOUT_DIALOG = [
  // held by open PR #1591; its conversion is written and tested, and lands when that PR does
  'src/modules/customers/pages/CustomersPage.tsx',
  'src/modules/catalog/pages/MedicinesPage.tsx',
  'src/modules/pos/components/POSSearchDialog.tsx',
  'src/modules/platform/pages/SecurityBackupPage.tsx',
];

const ROOTS = ['src/modules', 'src/shared'];

function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) {
      sourceFiles(full, out);
    } else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) {
      out.push(full);
    }
  }
  return out;
}

function count(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1;
}

/** Overlay sites whose panel is not a dialog, per file. */
function sitesWithoutDialog(): Map<string, number> {
  const found = new Map<string, number>();
  for (const file of ROOTS.flatMap((root) => sourceFiles(root))) {
    const text = readFileSync(file, 'utf8');
    const overlays = count(text, 'fixed inset-0');
    if (overlays === 0) continue;
    const dialogs = count(text, 'role="dialog"') + count(text, '<DialogBox');
    const missing = Math.max(0, overlays - dialogs);
    if (missing > 0) found.set(file, missing);
  }
  return found;
}

describe('every overlay panel is a dialog', () => {
  const found = sitesWithoutDialog();

  it('leaves no overlay without a dialog outside the measured allowlist', () => {
    expect([...found.keys()].sort()).toEqual([...KNOWN_WITHOUT_DIALOG].sort());
  });

  it('keeps the count falling, never growing', () => {
    const total = [...found.values()].reduce((a, b) => a + b, 0);
    expect(total).toBe(8);
  });

  it('keeps the allowlist honest: every name in it is still a real site', () => {
    for (const file of KNOWN_WITHOUT_DIALOG) {
      expect(found.get(file), `${file} is listed as broken but has no overlay without a dialog`).toBeGreaterThan(0);
    }
  });
});
