import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * A key that is never retired turns the next identical write into a replay of the last one.
 *
 * Two places retire a key, and both are counted here from the source:
 *   - the wrapper, once, for every POST that carries no key of its own: `if (res.ok) forgetAttemptKey(...)`;
 *   - each screen that keeps its own key across a retry (`retryKeyFor(store, sig)`), which must delete the entry
 *     right after the answer arrives. A missing delete is silent: the shop rings the same purchase order twice and
 *     the second one never reaches the server.
 */

const SRC = path.resolve(__dirname, '../..');

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\.(ts|tsx)$/.test(entry.name)) out.push(full);
  }
  return out;
}

const files = walk(SRC);
const rel = (f: string) => path.relative(SRC, f);

describe('every key that can outlive its request is retired', () => {
  it('retires the wrapper key on every success, from that one place', () => {
    const api = fs.readFileSync(path.join(SRC, 'shared', 'api', 'api.ts'), 'utf8');
    const onSuccess = api.match(/if \(res\.ok\) forgetAttemptKey\(/g) || [];
    expect(onSuccess).toHaveLength(1);
    // and nowhere else, so there is one rule to read
    const total = api.match(/forgetAttemptKey\(/g) || [];
    expect(total.length).toBe(3); // the definition, the success call above, and the 422 branch below
    expect(api).toMatch(/if \(code === 'idempotency_key_reused'\) forgetAttemptKey\(/);
  });

  it('deletes the screen\'s own key right after a successful answer, at every call site', () => {
    const missing: string[] = [];
    let sites = 0;
    for (const file of files) {
      const lines = fs.readFileSync(file, 'utf8').split('\n');
      lines.forEach((text, i) => {
        const m = text.match(/retryKeyFor\(\s*([A-Za-z_$][\w$]*\.current|[A-Za-z_$][\w$]*)\s*,/);
        if (!m) return;
        sites += 1;
        const store = m[1];
        // the answer arrives on this line or within the next few: the delete is the next thing that happens
        const window = lines.slice(i, i + 6).join('\n');
        const deleteRe = new RegExp(`delete\\s+${store.replace(/[.$]/g, (c) => '\\' + c)}\\s*\\[`);
        if (!deleteRe.test(window)) missing.push(`${rel(file)}:${i + 1} key kept in ${store}, never deleted`);
      });
    }
    expect(sites).toBeGreaterThan(0);
    expect(missing).toEqual([]);
  });
});
