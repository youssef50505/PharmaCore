import { describe, expect, it } from 'vitest';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

// Layering rules for the feature-sliced layout (see ARCHITECTURE_MAP.md):
//   shared/  may not import @/modules or @/app
//   modules/ may not import @/app  (app composes modules, not the other way round)
const srcRoot = __dirname;
const walk = (dir: string): string[] =>
  readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = join(dir, e.name);
    return e.isDirectory() ? walk(p) : [p];
  });
const sources = (sub: string) =>
  walk(join(srcRoot, sub)).filter((f) => /\.tsx?$/.test(f)).map((f) => ({ f: f.slice(srcRoot.length + 1).split('\\').join('/'), text: readFileSync(f, 'utf8') }));
const SPEC = /(?:from\s*|import\s*\(\s*|import\s+|vi\.\w+(?:<[^>]*>)?\(\s*)['"]([^'"]+)['"]/g;
const specs = (text: string) => [...text.matchAll(SPEC)].map((m) => m[1]);
const offenders = (sub: string, banned: RegExp) =>
  sources(sub).flatMap(({ f, text }) => specs(text).filter((s) => banned.test(s)).map((s) => `${f} -> ${s}`));

describe('architecture boundaries', () => {
  it('shared/ does not import modules or app', () => {
    expect(offenders('shared', /^@\/(modules|app)(\/|$)/)).toEqual([]);
  });
  it('shared/ and modules/ use no relative parent imports into other layers', () => {
    expect(offenders('shared', /^\.\.\/(modules|app)\b/)).toEqual([]);
  });
  it('modules/ do not import app', () => {
    expect(offenders('modules', /^@\/app(\/|$)/)).toEqual([]);
  });
  it('every feature module exposes a public index.ts barrel', () => {
    const modulesDir = join(srcRoot, 'modules');
    const moduleNames = readdirSync(modulesDir, { withFileTypes: true })
      .filter((e) => e.isDirectory())
      .map((e) => e.name);
    expect(moduleNames.length).toBeGreaterThanOrEqual(13);
    const missing = moduleNames.filter((m) => !existsSync(join(modulesDir, m, 'index.ts')));
    expect(missing).toEqual([]);
  });
});
