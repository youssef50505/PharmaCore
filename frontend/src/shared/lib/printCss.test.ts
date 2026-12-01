import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const css = fs.readFileSync(path.resolve(__dirname, '../../index.css'), 'utf-8');

describe('print stylesheet', () => {
  it('only reduces a page to its print area when the page has one', () => {
    // The blanket hide must be gated on body:has(.print-area): ungated it blanks
    // every element on pages without a print area (finance, ledger, reports...).
    const hide = css.match(/@media print\s*{[^}]*display:\s*none\s*!important/s);
    expect(hide).not.toBeNull();
    expect(hide![0]).toContain('body:has(.print-area)');
  });

  it('keeps the print area readable on paper', () => {
    expect(css).toContain('.print-area');
    expect(css).toMatch(/print-color-adjust:\s*exact/);
  });
});
