import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Where the Idempotency-Key is put on the wire, measured on the source itself.
 *
 * The header belongs to one place - `apiRequest` - so a screen written next month is protected without anyone
 * remembering to protect it. A screen that has to keep one key across a retry still passes its own header and is left
 * alone; what must not happen is a write that leaves without any key at all, which is how a double submit becomes two
 * invoices. A guard on a field is the same mistake the backend closed when it moved from per-route keys to one
 * middleware.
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

/** Every place that sends a write, and how it sends it. */
function writeSites() {
  const throughWrapper: { file: string; line: number }[] = [];
  const raw: { file: string; line: number; text: string }[] = [];
  for (const file of files) {
    const lines = fs.readFileSync(file, 'utf8').split('\n');
    lines.forEach((text, i) => {
      if (!/method:\s*['"](POST|PUT|PATCH|DELETE)['"]/.test(text)) return;
      if (rel(file) === path.join('shared', 'api', 'api.ts')) return; // the wrapper itself
      // a raw fetch can put its options on the next lines, so the whole call is looked at, not just this line
      const call = lines.slice(Math.max(0, i - 3), i + 1).join(' ');
      if (/\bfetch\(/.test(call)) raw.push({ file: rel(file), line: i + 1, text: call.trim() });
      else throughWrapper.push({ file: rel(file), line: i + 1 });
    });
  }
  return { throughWrapper, raw };
}

/**
 * The one write that is allowed to bypass the wrapper: the logout beacon. It is sent while the page is unloading, so
 * it uses `keepalive` and must not wait for anything; it moves no money and the server's own path list ignores it.
 * Any other entry here would need the same argument in the same breath.
 */
const ALLOWED_RAW = [{ file: path.join('shared', 'state', 'AppContext.tsx'), sends: 'POST', why: 'logout beacon, keepalive, no money' }];

describe('every write leaves through the one place that keys it', () => {
  it('has no write outside the wrapper except the logout beacon', () => {
    const { raw } = writeSites();
    const unexpected = raw.filter((r) => !ALLOWED_RAW.some((a) => a.file === r.file && a.sends === (r.text.match(/method:\s*['"](\w+)['"]/)?.[1] || '')));
    expect(unexpected.map((r) => `${r.file}:${r.line} ${r.text}`)).toEqual([]);
  });

  it('keys every POST that goes through the wrapper, from that one place', () => {
    const api = fs.readFileSync(path.join(SRC, 'shared', 'api', 'api.ts'), 'utf8');
    // one assignment, guarded by "the caller did not choose a key", and the salt that makes a retry stable
    const assignments = api.match(/headers\['Idempotency-Key'\]\s*=/g) || [];
    expect(assignments).toHaveLength(1);
    expect(api).toMatch(/if \(method === 'POST' && !hasHeader\(headers, 'Idempotency-Key'\)\)/);
    expect(api).toMatch(/attemptKeyFor\(method, cleanPath, options\.body\)/);
  });

  it('counts the write sites, so a new screen shows up in the number', () => {
    const { throughWrapper, raw } = writeSites();
    // the number is not a target: it is what the guard above walks. It is printed so a drop is visible in review.
    expect(throughWrapper.length).toBeGreaterThan(80);
    expect(raw.length).toBe(ALLOWED_RAW.length);
  });
});
