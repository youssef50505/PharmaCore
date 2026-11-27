import { describe, expect, it } from 'vitest';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

// Arabic-first product: every string a person reads must come from the i18n layer (`t()` from the
// shared dictionary, or `pick(en, ar)` for module copy). A bare English literal renders English in
// the Arabic UI and cannot be translated later without hunting through the JSX.
//
// This guard scans module and shared UI code for:
//   1. JSX text nodes that are plain English prose,
//   2. English literals in attributes a person can see or hear (placeholder, title, aria-label, alt, label),
//   3. `pick()` pairs whose Arabic side is missing or is just the English text again,
//   4. `t()` keys that are not in the dictionary (they render as the raw key).
//
// Non-prose strings (keyboard shortcuts, format names, brand names, sample URLs, layout
// placeholders) are listed in ALLOWED below with the reason they are not translated. Add a line
// comment `// i18n-exempt` on a line that genuinely cannot be translated.
const srcRoot = join(__dirname, '..');

const ALLOWED = new Set([
  // keyboard shortcuts and key names: the same on every keyboard layout
  'Alt+N', 'Alt+1..9', 'Alt+W', 'F9 / Ctrl+Enter', 'Enter', 'Insert / Shift+Enter', 'Del',
  // format and protocol names
  'CSV', 'PDF', 'EGP', 'QR', 'ETA / TLV QR',
  // brand names
  'InstaPay',
  // sample values for technical fields (a URL is typed as-is in both languages)
  'http://192.168.1.100:8000',
  'postgresql://pharmacore:pass@127.0.0.1:5432/pharmacore',
  // logo upload box placeholder: a picture slot, not a label
  'LOGO',
  // TypeScript type words that sit between angle brackets
  'Promise', 'Record', 'Partial', 'Readonly', 'Array', 'Map', 'Set', 'PageId',
]);

const USER_FACING_ATTR = /(placeholder|title|aria-label|alt|label)\s*=\s*"([A-Za-z][^"]{2,})"/g;
// `>` that opens a text node, never the `>` of an arrow function (`=> Promise<void>` reads as text).
const JSX_TEXT = /(?:^|[^=])\>\s*([A-Za-z][A-Za-z0-9 ,.'’:()/&+\-!?]{2,})\s*</g;
const ARABIC = /[\u0600-\u06FF]/;

function walk(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    return e.isDirectory() ? walk(p) : [p];
  });
}

const files = [...walk(join(srcRoot, 'modules')), ...walk(join(srcRoot, 'app')), ...walk(join(srcRoot, 'shared'))]
  .filter((f) => f.endsWith('.tsx') && !f.includes('.test.'))
  .map((f) => f.slice(srcRoot.length + 1).split('\\').join('/'));

function read(rel: string): string {
  return readFileSync(join(srcRoot, rel), 'utf8');
}

function inlineStrings(rel: string): string[] {
  const hits: string[] = [];
  read(rel)
    .split('\n')
    .forEach((line, i) => {
      if (line.includes('i18n-exempt')) return;
      for (const m of line.matchAll(JSX_TEXT)) {
        const text = m[1].trim();
        if (ARABIC.test(text) || ALLOWED.has(text)) continue;
        hits.push(`${rel}:${i + 1} jsx text "${text}"`);
      }
      for (const m of line.matchAll(USER_FACING_ATTR)) {
        const text = m[2].trim();
        if (ARABIC.test(text) || ALLOWED.has(text)) continue;
        hits.push(`${rel}:${i + 1} ${m[1]}="${text}"`);
      }
    });
  return hits;
}

describe('no hardcoded English in the UI', () => {
  it('scans a non-trivial set of files', () => {
    expect(files.length).toBeGreaterThanOrEqual(40);
  });

  it.each(files)('%s goes through i18n', (f) => {
    expect(inlineStrings(f)).toEqual([]);
  });
});

describe('bilingual copy is really bilingual', () => {
  it.each(files)('%s translates both sides of every pick()', (f) => {
    const bad: string[] = [];
    read(f)
      .split('\n')
      .forEach((line, i) => {
        for (const m of line.matchAll(/\bpick\(\s*(['"])((?:(?!\1).)*)\1\s*,\s*(['"])((?:(?!\3).)*)\3/g)) {
          const en = m[2];
          const ar = m[4];
          if (!en.trim() && !ar.trim()) continue;
          // a dynamic argument (a template literal or a variable) cannot be checked here
          if (en.includes('${') || ar.includes('${')) continue;
          if (!ARABIC.test(ar)) bad.push(`${f}:${i + 1} pick("${en}", "${ar}") has no Arabic`);
        }
      });
    expect(bad).toEqual([]);
  });
});

describe('dictionary coverage', () => {
  const dictKeys = new Set(
    [...read('shared/i18n/i18n.ts').matchAll(/^\s{2}([a-zA-Z0-9_]+):\s*\{\s*en:/gm)].map((m) => m[1])
  );

  it('has dictionary entries to check against', () => {
    expect(dictKeys.size).toBeGreaterThan(80);
  });

  it.each(files)('%s only uses keys that exist', (f) => {
    const missing: string[] = [];
    read(f)
      .split('\n')
      .forEach((line, i) => {
        for (const m of line.matchAll(/\bt\(\s*(['"])([a-zA-Z0-9_]+)\1\s*\)/g)) {
          if (!dictKeys.has(m[2])) missing.push(`${f}:${i + 1} t('${m[2]}') is not in the dictionary`);
        }
      });
    expect(missing).toEqual([]);
  });
});
