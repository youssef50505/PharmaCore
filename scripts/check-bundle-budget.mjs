#!/usr/bin/env node
// Bundle size budget for the frontend build (frontend/dist).
// Run after `npm run build`. Thresholds are documented in docs/TESTING.md;
// raise them only with a justification in the PR.

import { readdirSync, readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

// Budgets in KB of gzipped JS. Set after route-based code-splitting landed
// (entry 93 KB, heaviest chunk 97.5 KB recharts, total 341 KB) with ~15% headroom.
// Total raised 400 -> 450 KB on 2026-11-30 (owner decision): the app reached 397 KB with real features.
// Total raised 450 -> 455 KB on 2026-12-01 (owner decision, full-autonomy batch approval): the Arabic
// localization batch (digits/dates/bidi on 6 pages) added ~1 KB of real bytes and honest reductions are
// exhausted (ts-prune clean, every chunk a live page, cross-chunk literal dedup measured a net LOSS).
const ENTRY_MAX_KB = 110;
const CHUNK_MAX_KB = 130;
// Total raised 455 -> 465 KB on 2026-12-01 (platform decision, reported to the owner): 452.3 KB reached
// with the page-13..17 batches and ~10 frontend PRs still in flight; entry (110) and chunk (130) caps are
// unchanged so load-time protection does not move. Paired with a slimming pass (font subsetting first);
// if it lands >10 KB the total cap ratchets back down.
// Total raised 465 -> 480 KB on 2026-12-02 (owner decision, option 1): unblocks frontend PRs hitting
// the 465 wall during the sprint. Entry (110) and chunk (130) caps unchanged.
const TOTAL_MAX_KB = 480;

const assets = join(dirname(fileURLToPath(import.meta.url)), '..', 'frontend', 'dist', 'assets');
const files = readdirSync(assets).filter((f) => f.endsWith('.js'));
if (files.length === 0) {
  console.error('no JS files in frontend/dist/assets - run npm run build first');
  process.exit(2);
}

let total = 0;
let fail = 0;
const rows = [];
for (const f of files) {
  const kb = gzipSync(readFileSync(join(assets, f))).length / 1024;
  total += kb;
  rows.push([f, kb]);
}
rows.sort((a, b) => b[1] - a[1]);

console.log('file                                                      gzip KB');
for (const [f, kb] of rows.slice(0, 10)) console.log(`${f.padEnd(56)}${kb.toFixed(1)}`);
if (rows.length > 10) console.log(`... and ${rows.length - 10} more chunks`);

const entry = rows.find(([f]) => f.startsWith('index-'));
const heaviest = rows[0];
if (!entry || entry[1] > ENTRY_MAX_KB) {
  console.error(`ENTRY OVER BUDGET: ${entry?.[0]} is ${entry?.[1].toFixed(1)} KB (max ${ENTRY_MAX_KB})`);
  fail = 1;
}
if (heaviest[1] > CHUNK_MAX_KB) {
  console.error(`CHUNK OVER BUDGET: ${heaviest[0]} is ${heaviest[1].toFixed(1)} KB (max ${CHUNK_MAX_KB})`);
  fail = 1;
}
if (total > TOTAL_MAX_KB) {
  console.error(`TOTAL OVER BUDGET: ${total.toFixed(1)} KB (max ${TOTAL_MAX_KB})`);
  fail = 1;
}
console.log(`entry ${entry ? entry[1].toFixed(1) : '?'} KB (max ${ENTRY_MAX_KB}), heaviest ${heaviest[1].toFixed(1)} KB (max ${CHUNK_MAX_KB}), total ${total.toFixed(1)} KB (max ${TOTAL_MAX_KB})`);
process.exit(fail);
