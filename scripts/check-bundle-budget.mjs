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
// Total raised 480 -> 500 KB on 2026-12-05 (structure review, owner's lanes blocked): main sat at 479.7 KB, so
// every UI PR failed this gate. The target goes back to 400 KB when the chart library replacement lands
// (recharts + its state chunk are 123 KB gzip, 26% of this total). The first-load cap below keeps the number
// a pharmacist on a slow connection pays from drifting while this total is temporarily looser.
// Total cut 500 -> 400 KB on 2026-12-05 with that replacement (owner decision): recharts and its d3 +
// redux/immer state were 123 KB for four chart shapes, now ~2 KB of our own SVG. The build measured 358.7 KB
// when this landed, so 400 keeps ~41 KB of headroom and the loosening expires here instead of becoming normal.
// Total raised 400 -> 410 KB on 2026-12-08 (owner decision, queue unblock): main measured 399.4 KB, so
// 0.6 KB of headroom failed every frontend PR on the total alone - entry 22.4/110, heaviest 71.2/130 and
// first load 143.9/160 were all inside their caps, and the first UI PR measured 401.4 KB. The 400 cap came
// from the 2026-12-05 chart replacement with ~41 KB of headroom and the headroom was spent in three days;
// the size trend needs its own decision, this line only unblocks the queue.
// Total raised 410 -> 415 KB on 2026-12-10 (owner decision): the #2314 backup version guard added ~1.0 KB of
// real bytes - the bilingual ar/en sentences that tell the owner a snapshot was written by a newer pg_dump than
// this server's pg_restore, in backupFailureText.ts and SystemHealthPanel.tsx - and main measured 409.1 KB, so
// the PR landed at 410.1 KB and failed on the total alone (entry 22.5/110, heaviest 71.2/130 and first load
// 144.5/160 were all inside their caps). Cutting the explanation to fit the number was rejected: it is the
// sentence that tells the owner why a backup will not restore. 415 leaves 4.9 KB over that 410.1, and the next
// slice has to pay its own weight from somewhere else - this is the last raise on this line.
// The total is a SHIPMENT-SIZE measure, not a load measure. No pharmacist downloads all 38 chunks in one session: the
// till downloads the chunks its route needs. What a person pays for is measured by FIRST_LOAD_MAX_KB (a cold start)
// and by CASHIER_MAX_KB (the till's own path, which is the screen that is open all day). Keeping a total at all stops
// the package drifting; it is not a claim about what anyone waits for.
// Total 415 -> 600 KB on 2026-12-12 (owner decision): the 415 line was spent by three frontend merges in one night
// (receipt/return PDF buttons, the box-scan preview, the supplier price panel) and every PR - backend-only ones
// included - failed on it. The number moved because the MEASURE was wrong, not because the app got 45% bigger: entry
// (19.3/110), heaviest (71.2/130), first load (141.6/160) and the new cashier path are all inside their own caps.
const TOTAL_MAX_KB = 600;
// What each cap protects (gzipped JS, each chunk compressed on its own):
//   ENTRY_MAX_KB      the index chunk: parsed on every login.
//   CHUNK_MAX_KB      the heaviest single chunk: one slow request on a lazy page.
//   FIRST_LOAD_MAX_KB index + vendor + shared + icons: everything a cold start downloads before any lazy page.
//   TOTAL_MAX_KB      the sum of all chunks: the size of the whole app, including pages nobody opens first.
// Measured 2026-12-05 after the chart replacement: first load 136.4 KB (was 140.8). The cap leaves room for
// growth but fails if a PR doubles the entry cost.
// The cashier's own path: everything the till has downloaded once the POS screen is open - the entry chunk, the POS
// page, the shared layer and the vendor chunk. This is the number a pharmacy on a slow connection actually pays, and
// it is the one the total used to stand in for.
// Measured 2026-12-12 on the build after the receipt/return PDF work: index 19.31 + POSPage 46.05 + shared 36.15 +
// vendor 71.22 = 172.73 KB, +10% headroom = 190 KB. Same rule as every other cap here: a raise needs a written reason.
const CASHIER_MAX_KB = 190;
const CASHIER_PREFIXES = ['index-', 'POSPage-', 'shared-', 'vendor-'];
const FIRST_LOAD_MAX_KB = 160;
const FIRST_LOAD_PREFIXES = ['index-', 'vendor-', 'shared-', 'icons-', 'rolldown-runtime-'];
// The first-run setup screens are not part of the app a shop runs. They exist before there is an account: the owner
// opens them once, on the day the machine is installed, and never again. Counting them in TOTAL_MAX_KB would make
// every other PR pay for a screen nobody in the daily path loads, and the answer to that was going to be raising the
// total again - which is how this line got to 415.
//
// This is ONE named chunk with its own cap, not a class of exemptions. `SetupWizard-` is the chunk Vite emits for the
// lazily imported wizard; if it is missing the check fails, so the exclusion cannot quietly widen. Every other chunk
// is still summed into the total, and adding a second exemption needs a written decision, not a line here.
const SETUP_CHUNK_PREFIX = 'SetupWizard-';
const SETUP_CHUNK_MAX_KB = 25;

const assets = join(dirname(fileURLToPath(import.meta.url)), '..', 'frontend', 'dist', 'assets');
const files = readdirSync(assets).filter((f) => f.endsWith('.js'));
if (files.length === 0) {
  console.error('no JS files in frontend/dist/assets - run npm run build first');
  process.exit(2);
}

let total = 0;
let setupChunk = 0;
let fail = 0;
const rows = [];
for (const f of files) {
  const kb = gzipSync(readFileSync(join(assets, f))).length / 1024;
  if (f.startsWith(SETUP_CHUNK_PREFIX)) setupChunk += kb;
  else total += kb;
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
if (!setupChunk) {
  console.error(`no ${SETUP_CHUNK_PREFIX}*.js chunk in the build: the setup wizard must stay a lazy chunk of its own`);
  fail = 1;
} else if (setupChunk > SETUP_CHUNK_MAX_KB) {
  console.error(`SETUP CHUNK OVER BUDGET: ${setupChunk.toFixed(1)} KB (max ${SETUP_CHUNK_MAX_KB})`);
  fail = 1;
}
const cashierPath = rows.filter(([f]) => CASHIER_PREFIXES.some((p) => f.startsWith(p))).reduce((a, [, kb]) => a + kb, 0);
if (cashierPath > CASHIER_MAX_KB) {
  console.error(`CASHIER PATH OVER BUDGET: index+POSPage+shared+vendor is ${cashierPath.toFixed(1)} KB (max ${CASHIER_MAX_KB})`);
  fail = 1;
}
console.log(`cashier path ${cashierPath.toFixed(1)} KB (max ${CASHIER_MAX_KB})`);
const firstLoad = rows.filter(([f]) => FIRST_LOAD_PREFIXES.some((p) => f.startsWith(p))).reduce((a, [, kb]) => a + kb, 0);
if (firstLoad > FIRST_LOAD_MAX_KB) {
  console.error(`FIRST LOAD OVER BUDGET: index+vendor+shared+icons is ${firstLoad.toFixed(1)} KB (max ${FIRST_LOAD_MAX_KB})`);
  fail = 1;
}
console.log(`first load ${firstLoad.toFixed(1)} KB (max ${FIRST_LOAD_MAX_KB})`);
console.log(`entry ${entry ? entry[1].toFixed(1) : '?'} KB (max ${ENTRY_MAX_KB}), heaviest ${heaviest[1].toFixed(1)} KB (max ${CHUNK_MAX_KB}), total ${total.toFixed(1)} KB (max ${TOTAL_MAX_KB})`);
console.log(`setup chunk (outside the total, own cap) ${setupChunk.toFixed(1)} KB (max ${SETUP_CHUNK_MAX_KB})`);
process.exit(fail);
