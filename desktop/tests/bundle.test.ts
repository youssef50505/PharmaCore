import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// The sandboxed preload can only require 'electron', so the build bundles everything else into dist/preload.js.
describe('preload bundle', () => {
  const file = path.resolve(__dirname, '..', 'dist', 'preload.js');
  it.skipIf(!fs.existsSync(file))('has no relative requires', () => {
    const src = fs.readFileSync(file, 'utf8');
    const requires = [...src.matchAll(/require\(\s*["']([^"']+)["']\s*\)/g)].map((m) => m[1]);
    expect(requires.filter((r) => r.startsWith('.') || r.startsWith('/'))).toEqual([]);
    expect(requires.filter((r) => r !== 'electron')).toEqual([]);
  });
});
