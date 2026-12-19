import { describe, expect, it } from 'vitest';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { formatSize } from '@/shared/i18n/i18n';

// The size of a backup, a database or an upload is one fact, so it must read one way everywhere.
// Before formatSize existed, four screens each built their own string and the same 440 KB backup could read
// "440 ك.ب", "0.42 MB", "0,٤٢ MB" or "430.00 MB" depending on the page. These tests pin the wording, and the
// last one fails if any screen goes back to formatting bytes itself.

describe('formatSize', () => {
  it('keeps whole bytes whole and scales past 1024', () => {
    expect(formatSize(0, 'en')).toBe('0 B');
    expect(formatSize(512, 'en')).toBe('512 B');
    expect(formatSize(1023, 'en')).toBe('1,023 B'); // grouped like every other number on the screen
    expect(formatSize(1536, 'en')).toBe('1.5 KB');
    expect(formatSize(104 * 1024, 'en')).toBe('104 KB');
    expect(formatSize(1024 * 1024, 'en')).toBe('1 MB');
    expect(formatSize(2.5 * 1024 ** 3, 'en')).toBe('2.5 GB');
  });

  it('never scales past GB, never goes negative, and treats an empty value as zero', () => {
    expect(formatSize(5 * 1024 ** 4, 'en')).toBe('5,120 GB');
    expect(formatSize(-1, 'en')).toBe('0 B');
    expect(formatSize(null, 'en')).toBe('0 B');
    expect(formatSize(undefined, 'ar')).toBe('0 ب');
  });

  it('translates the unit and keeps the digits Latin in the Arabic UI', () => {
    // Sizes are technical readings: the owner wants 104 ك.ب, not ١٠٤ ك.ب. Money and counts stay Arabic-Indic.
    expect(formatSize(104 * 1024, 'ar')).toBe('104 ك.ب');
    expect(formatSize(1536, 'ar')).toBe('1.5 ك.ب');
    expect(formatSize(3 * 1024 ** 3, 'ar')).toBe('3 ج.ب');
    expect(formatSize(0, 'ar')).toBe('0 ب');
  });

  it('never leaves an Arabic-Indic digit or a Latin unit in a size', () => {
    for (const bytes of [0, 512, 1536, 104 * 1024, 0.42 * 1024 * 1024, 3 * 1024 ** 3]) {
      for (const lang of ['ar', 'en'] as const) {
        const s = formatSize(bytes, lang);
        expect(s).not.toMatch(/[\u0660-\u0669]/); // no Arabic-Indic digits: one digit system per screen
        if (lang === 'ar') expect(s).not.toMatch(/(^|\s)(B|KB|MB|GB)$/); // unit translated, not left in English
      }
    }
  });

  it('gives the same size the same wording whatever the language switch does', () => {
    // the shape is identical: digits, one space, unit. A screen can line these up without measuring text.
    for (const bytes of [512, 1536, 104 * 1024, 2.5 * 1024 ** 3]) {
      expect(formatSize(bytes, 'en')).toMatch(/^\S+ \S+$/);
      expect(formatSize(bytes, 'ar')).toMatch(/^\S+ \S+$/);
    }
  });
});

// Guard: nobody formats a byte size by hand any more. A file that divides by 1024 and prints its own unit is
// the defect this helper removed, so the test names it instead of waiting for a screenshot to show the drift.
const srcRoot = join(__dirname, '..', '..');
const walk = (dir: string): string[] =>
  readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    return e.isDirectory() ? walk(p) : [p];
  });
const stripComments = (text: string) =>
  text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

describe('size formatting has one source', () => {
  it('no screen outside shared/i18n builds its own byte-size string', () => {
    const offenders = walk(srcRoot)
      .filter((f) => /\.tsx?$/.test(f) && !f.endsWith('.test.ts') && !f.endsWith('.test.tsx'))
      .filter((f) => !f.endsWith(join('shared', 'i18n', 'i18n.ts')))
      .map((f) => ({ f: f.slice(srcRoot.length + 1), text: stripComments(readFileSync(f, 'utf8')) }))
      .filter(({ text }) => /(1024\s*\*\s*1024|\/\s*1024\b)/.test(text) && /(KB|MB|GB|ك\.ب|م\.ب|ج\.ب|ميجا)/.test(text))
      .map(({ f }) => f);
    expect(offenders).toEqual([]);
  });
});
