/**
 * PharmaCore ERP — Electron long-run session stability soak.
 *
 * Launches the real desktop app (main + renderer + FastAPI/SQLite sidecar) exactly like the e2e
 * suite, then drives realistic repeated use for a sustained window: POS sales, navigation across
 * pages, idle periods, and lock/unlock cycles. Every SAMPLE_MS it records:
 *   - RSS of the Electron main process, all renderers (summed), the GPU process, and the sidecar
 *   - /proc fd counts for main and sidecar
 *   - renderer JS heap, DOM nodes, documents, and JS event listeners (CDP Performance metrics)
 *
 * The point is the shape of each curve: healthy means every metric plateaus after warmup; a
 * monotonically rising slope is a leak to profile. Results land in a CSV and a summary table.
 *
 * Usage:
 *   xvfb-run -a node e2e/soak.mjs
 * Env:
 *   PHARMACORE_SOAK_MINUTES   Soak window in minutes (default 27)
 *   PHARMACORE_SOAK_CSV       CSV output path (default /tmp/pharmacore-soak.csv)
 *   PHARMACORE_E2E_NO_SANDBOX "1" passes --no-sandbox to Electron (CI containers)
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const DESKTOP_DIR = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(DESKTOP_DIR, '..');
const SOAK_MINUTES = Number(process.env.PHARMACORE_SOAK_MINUTES || 27);
// SCALE compresses the human-paced waits (nav settle, post-sale, idle) for
// dense sandbox windows; sampling stays on its own interval.
const SCALE = Number(process.env.PHARMACORE_SOAK_SCALE || 1);
const CSV_PATH = process.env.PHARMACORE_SOAK_CSV || '/tmp/pharmacore-soak.csv';
const SHOT_DIR = process.env.RUNNER_TEMP || '/tmp';
const SAMPLE_MS = Number(process.env.PHARMACORE_SOAK_SAMPLE_SEC || 30) * 1000;
const require = createRequire(import.meta.url);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function loadPlaywrightElectron() {
  const candidates = [
    () => require('playwright-core'),
    () => require('playwright'),
    () => require(path.join(REPO_ROOT, 'frontend', 'node_modules', 'playwright-core')),
    () => require(path.join(REPO_ROOT, 'frontend', 'node_modules', 'playwright')),
  ];
  for (const loader of candidates) {
    try {
      const mod = loader();
      if (mod && mod._electron) return mod._electron;
    } catch { /* next */ }
  }
  throw new Error('playwright-core not found');
}

function resolveElectronBinary() {
  try {
    const bin = require(path.join(DESKTOP_DIR, 'node_modules', 'electron'));
    if (typeof bin === 'string' && fs.existsSync(bin)) return bin;
  } catch { /* fall through */ }
  const direct = path.join(DESKTOP_DIR, 'node_modules', 'electron', 'dist', 'electron');
  if (fs.existsSync(direct)) return direct;
  throw new Error('Electron binary not found');
}

function resolvePythonExecutable() {
  if (process.env.PHARMACORE_PYTHON) return process.env.PHARMACORE_PYTHON;
  for (const p of ['/tmp/venv/bin/python', 'python3']) {
    try { execFileSync(p, ['--version'], { stdio: 'pipe' }); return p; } catch { /* next */ }
  }
  return 'python3';
}

function allocateFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

const SIDEBAR_PAGES = [
  { id: 'dashboard', en: 'Dashboard', ar: 'لوحة التحكم' },
  { id: 'pos', en: 'Point of Sale (POS)', ar: 'نقطة البيع (الكاشير)' },
  { id: 'medicines', en: 'Medicines', ar: 'إدارة الأدوية' },
  { id: 'inventory', en: 'Inventory', ar: 'إدارة المخزون' },
  { id: 'reports', en: 'Reports & Analytics', ar: 'التقارير والتحليلات' },
  { id: 'shifts', en: 'Shift & Cash Drawer', ar: 'الشفت والدرج' },
  { id: 'settings', en: 'Settings', ar: 'الإعدادات' },
];
const PAGE_BY_ID = Object.fromEntries(SIDEBAR_PAGES.map((p) => [p.id, p]));
const escapeRegex = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

async function navigateSidebar(page, pageId) {
  const meta = PAGE_BY_ID[pageId];
  // Leak-bisect mode: full document reload per navigation instead of SPA swap.
  // If renderer memory stops growing in this mode, retention happens across SPA
  // mount/unmount (detached trees), not in rendering itself.
  if (process.env.PHARMACORE_SOAK_NAV_MODE === 'reload') {
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.locator('aside nav').first().waitFor({ state: 'visible', timeout: 30000 });
  }
  const nav = page.locator('aside nav');
  // as in desktop-app.spec.mjs: the notifications button also announces its unread count in words
  const unread = '(\\s*[،,]\\s*[0-9٠-٩]+\\s*(غير مقروء|unread))?';
  const labelPattern = new RegExp(`^(${escapeRegex(meta.ar)}|${escapeRegex(meta.en)})(\\s*[0-9٠-٩]+)?${unread}$`);
  const btn = nav.locator('button').filter({ hasText: labelPattern }).first();
  await btn.waitFor({ state: 'visible', timeout: 10000 });
  await btn.scrollIntoViewIfNeeded();
  await btn.click();
  const headerTitle = page.locator('header h2');
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const txt = (await headerTitle.innerText()).trim();
    if (txt === meta.ar || txt === meta.en) break;
    await sleep(120);
  }
  await page.waitForTimeout(350);
}

/** One POS cash sale with one item; tolerant of slow ticks so the soak never dies on a hiccup. */
async function doPosSale(page, arabicQuery) {
  await navigateSidebar(page, 'pos');
  // Defensive: close a lingering receipt modal from a previous cycle.
  const stale = page.locator('.fixed').filter({ hasText: /(طباعة الإيصال|Print receipt)/ });
  if ((await stale.count()) > 0) {
    await stale.first().locator('button').first().click().catch(() => {});
    await page.waitForTimeout(300);
  }
  await page.keyboard.press('Escape').catch(() => {});
  const searchBtn = page.locator('#main-content button').filter({ hasText: /(بحث|Search).*F2/ }).first();
  await searchBtn.click();
  const searchInput = page.locator('input[placeholder*="الباركود"], input[placeholder*="Scan barcode"]').first();
  await searchInput.waitFor({ state: 'visible', timeout: 8000 });
  await searchInput.fill(arabicQuery);
  await page.waitForTimeout(400);
  // Prefer the named product; if demo stock ran out mid-run the search hides it,
  // so fall back to a broad query and buy the first priced (in-stock) result.
  let picked = false;
  for (const [query, pattern] of [[arabicQuery, arabicQuery], ['ا', /[0-9٠-٩]/]]) {
    if (query !== arabicQuery) {
      await searchInput.fill(query);
      await page.waitForTimeout(400);
    }
    try {
      const cand = page.locator('.fixed button').filter({ hasText: pattern }).first();
      await cand.waitFor({ state: 'visible', timeout: 8000 });
      await cand.click();
      picked = true;
      break;
    } catch { /* fall back to the broader query */ }
  }
  if (!picked) {
    // Diagnostic: what is actually on screen in the picker when nothing matches?
    const overlayText = await page.locator('.fixed:visible').last().innerText().catch(() => '(no visible .fixed)');
    const inputVal = await searchInput.inputValue().catch(() => '(no input)');
    const diag = await page.evaluate(async () => {
      const token = localStorage.getItem('pharmacore_token');
      const out = {};
      try {
        const st = await fetch('/_pharmacore/server-state');
        out.serverState = await st.json();
      } catch (e) { out.serverState = 'ERR ' + String(e).slice(0, 60); }
      try {
        const r = await fetch('/api/medicines?branch_id=1&limit=5&offset=0', { headers: { Authorization: `Bearer ${token}` } });
        out.medsViaProxy = `${r.status} ${(await r.text()).slice(0, 200)}`;
      } catch (e) { out.medsViaProxy = 'ERR ' + String(e).slice(0, 60); }
      return out;
    }).catch((e) => ({ error: String(e).slice(0, 120) }));
    console.log(`[pick-fail] query=${arabicQuery} input="${inputVal.slice(0, 40)}" overlay=${JSON.stringify(overlayText.slice(0, 300))} diag=${JSON.stringify(diag)}`);
    throw new Error(`no sellable product found for query: ${arabicQuery}`);
  }
  await page.waitForTimeout(250);
  // Debug: confirm the pick actually put a row in the cart before completing.
  const cartRows = await page.locator('#main-content tbody tr, #main-content [class*="cart"] [class*="row"]').count();
  console.log(`[pick] query=${arabicQuery} cartRows=${cartRows}`);
  const completeBtn = page.locator('#main-content button').filter({ hasText: /(إتمام البيع|Complete Sale)/ }).first();
  await completeBtn.waitFor({ state: 'visible', timeout: 8000 });
  if (await completeBtn.isDisabled()) throw new Error('complete-sale disabled');
  await completeBtn.click();
  const receiptModal = page.locator('.fixed').filter({ hasText: /(إيصال البيع|Sales Receipt)/ }).first();
  await receiptModal.waitFor({ state: 'visible', timeout: 15000 });
  await receiptModal.locator('button').first().click();
  await receiptModal.waitFor({ state: 'hidden', timeout: 5000 });
}

/** Lock via the server API, wait for the overlay, unlock with the owner password. */
async function doLockUnlock(page) {
  await page.evaluate(async () => {
    const token = localStorage.getItem('pharmacore_token');
    await fetch('/api/sessions/lock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ last_activity_at: new Date().toISOString() }),
    });
  });
  // The overlay appears when the app's next heartbeat sees the locked session (<= 30 s).
  const overlay = page.locator('[aria-label="الشاشة مقفولة"], [aria-label="Screen locked"]').first();
  await overlay.waitFor({ state: 'visible', timeout: 45000 });
  // No PIN was set, so the lock screen opens in password mode.
  const usePassword = overlay.locator('button').filter({ hasText: /(استخدم كلمة المرور|Use password)/ });
  if ((await usePassword.count()) > 0) await usePassword.first().click();
  await overlay.locator('input').first().fill('admin123');
  await overlay.locator('button[type="submit"], button:has-text("فتح القفل"), button:has-text("Unlock")').first().click();
  await overlay.waitFor({ state: 'hidden', timeout: 15000 });
}

/** Clear a stuck overlay (picker, receipt, lock) so the next cycle can drive the app. */
async function recoverUi(page) {
  await page.keyboard.press('Escape').catch(() => {});
  await page.waitForTimeout(400);
  await page.keyboard.press('Escape').catch(() => {});
  await page.waitForTimeout(400);
  const overlays = page.locator('.fixed:visible');
  const n = await overlays.count();
  for (let i = 0; i < n; i += 1) {
    const ov = overlays.nth(i);
    const dismiss = ov.locator('button').filter({ hasText: /(إغلاق|إلغاء|لاحقاً|بعدين|✕|×|Close|Cancel|Later)/ }).first();
    try {
      if ((await dismiss.count()) > 0) await dismiss.click({ timeout: 2000 });
      else await ov.locator('button').first().click({ timeout: 2000 });
    } catch { /* overlay may have closed already */ }
    await page.waitForTimeout(300);
  }
  // If the sidebar is still not actionable, reload to a clean app state.
  try {
    await page.locator('aside nav button').first().click({ trial: true, timeout: 3000 });
  } catch {
    console.log('[recover] sidebar blocked; reloading');
    await page.reload().catch(() => {});
    // The quick-switch PIN modal can reappear after a reload in shared-device mode.
    const pinModal = page.locator('.fixed').filter({ hasText: /(رقمي السري للتبديل السريع|quick-switch)/ });
    try {
      await pinModal.waitFor({ state: 'visible', timeout: 5000 });
      await pinModal.locator('button').filter({ hasText: /(بعدين|Later)/ }).first().click();
    } catch { /* no PIN modal */ }
    await page.locator('aside nav').waitFor({ state: 'visible', timeout: 30000 });
  }
  await page.waitForTimeout(500);
}

const SOAK_PIN = '1234';

async function enableSharedDeviceMode(page) {
  await page.evaluate(async () => {
    const token = localStorage.getItem('pharmacore_token');
    await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ settings: { shared_device_mode: 'true', session_idle_lock_minutes: '10' } }),
    });
  });
  await page.reload();
  await page.waitForTimeout(2500);
  // Turning shared-device mode on asks the signed-in user to set a quick-switch PIN; it covers the
  // whole app, so it must be completed before anything else can click.
  const pinModal = page.locator('.fixed').filter({ hasText: /(رقمي السري للتبديل السريع|quick.switch PIN|Quick Switch PIN)/ });
  if ((await pinModal.count()) > 0) {
    // Skip PIN setup: with no PIN the lock screen unlocks with the password directly.
    await pinModal.locator('button').filter({ hasText: /(بعدين|Later)/ }).first().click();
    await pinModal.waitFor({ state: 'hidden', timeout: 10000 });
  }
}

// ---- process sampling -----------------------------------------------------------------------

function psTable() {
  const out = execFileSync('ps', ['-eo', 'pid=,ppid=,rss=,args='], { encoding: 'utf-8' });
  return out.split('\n').map((line) => {
    const m = line.trim().match(/^(\d+)\s+(\d+)\s+(\d+)\s+(.*)$/);
    return m ? { pid: Number(m[1]), ppid: Number(m[2]), rssKb: Number(m[3]), args: m[4] } : null;
  }).filter(Boolean);
}

function fdCount(pid) {
  try { return fs.readdirSync(`/proc/${pid}/fd`).length; } catch { return 0; }
}

// Capture a V8 heap snapshot of the POS page via CDP (after a forced GC, so only RETAINED
// objects appear). Diffing an early vs late snapshot names whatever the renderer retains:
// ArrayBuffers show with byteLength and retainers even though JSHeapUsedSize undercounts them.
const HEAP_SNAPSHOTS = process.env.PHARMACORE_SOAK_HEAP_SNAPSHOTS !== '0';
async function captureHeapSnapshot(page, outPath) {
  const session = await page.context().newCDPSession(page);
  try {
    await session.send('HeapProfiler.enable');
    const chunks = [];
    const onChunk = ({ chunk }) => chunks.push(chunk);
    session.on('HeapProfiler.addHeapSnapshotChunk', onChunk);
    await session.send('HeapProfiler.collectGarbage');
    await session.send('HeapProfiler.takeHeapSnapshot', { reportProgress: false });
    session.off('HeapProfiler.addHeapSnapshotChunk', onChunk);
    const body = chunks.join('');
    fs.writeFileSync(outPath, body);
    console.log(`[heap] snapshot -> ${outPath} (${(body.length / 1048576).toFixed(1)}MB)`);
  } finally {
    await session.detach().catch(() => {});
  }
}

// Sum one field of /proc/<pid>/smaps_rollup across pids (kB). Linux-only; 0 on failure.
function smapsRollupKb(pids, field) {
  let total = 0;
  for (const pid of pids) {
    try {
      const text = fs.readFileSync(`/proc/${pid}/smaps_rollup`, 'utf-8');
      const m = text.match(new RegExp(`^${field}:\\s+(\\d+) kB`, 'm'));
      if (m) total += Number(m[1]);
    } catch { /* process may have exited */ }
  }
  return total;
}

function sampleProcesses(mainPid) {
  const rows = psTable();
  const isElectron = (r) => r.args.includes('electron') || r.args.includes('pharmacore-desktop');
  const typeOf = (r, t) => r.args.includes(`--type=${t}`);
  let main = 0, renderer = 0, gpu = 0, sidecar = 0, sidecarPid = 0;
  const rendererPids = [];
  for (const r of rows) {
    if (r.pid === mainPid) main = r.rssKb;
    else if (isElectron(r) && typeOf(r, 'renderer')) { renderer += r.rssKb; rendererPids.push(r.pid); }
    else if (isElectron(r) && typeOf(r, 'gpu-process')) gpu += r.rssKb;
    else if ((r.args.includes('uvicorn') || r.args.includes('pharmacore-engine')) && !r.args.includes('grep')) {
      sidecar += r.rssKb;
      sidecarPid = sidecarPid || r.pid;
    }
  }
  // Native breakdown of renderer RSS: anonymous (malloc/V8-external/canvas/raster) vs
  // shared-mem (GPU-shared buffers) vs file-backed (mmap'd assets, code). A leak with flat
  // JS heap shows up in exactly one of these.
  const rendAnonKb = smapsRollupKb(rendererPids, 'Anonymous');
  const rendShmemKb = smapsRollupKb(rendererPids, 'RssShmem');
  const rendFileKb = smapsRollupKb(rendererPids, 'RssFile');
  return { mainKb: main, rendererKb: renderer, gpuKb: gpu, sidecarKb: sidecar, mainFd: fdCount(mainPid), sidecarFd: sidecarPid ? fdCount(sidecarPid) : 0, rendAnonKb, rendShmemKb, rendFileKb };
}

// ---- trend analysis --------------------------------------------------------------------------

function linSlope(values) {
  const n = values.length;
  if (n < 3) return 0;
  const xs = values.map((_, i) => i);
  const mx = xs.reduce((a, b) => a + b, 0) / n;
  const my = values.reduce((a, b) => a + b, 0) / n;
  let num = 0, den = 0;
  for (let i = 0; i < n; i++) {
    num += (xs[i] - mx) * (values[i] - my);
    den += (xs[i] - mx) ** 2;
  }
  return den === 0 ? 0 : num / den;
}


// ---- shared trend reporting (both drivers) -----------------------------------------------------

// A leak rises ~linearly; a bounded cache fills fast then flattens. Split the run into
// thirds and compare the mean of each third: flag only when the final third is still
// growing at a similar pace to the middle third (no plateau in sight).
function fmtMetric(samples, name, pick, unit) {
  const vals = samples.map(pick);
  if (vals.length < 6) return `${name}: not enough samples`;
  const first = vals.slice(0, 5).reduce((a, b) => a + b, 0) / 5;
  const last = vals.slice(-5).reduce((a, b) => a + b, 0) / 5;
  const slope = linSlope(vals);
  const slopePerMin = slope * (60_000 / SAMPLE_MS);
  const growth = last - first;
  const thirdLen = Math.floor(vals.length / 3);
  const thirdMean = (slice) => slice.reduce((a, b) => a + b, 0) / slice.length;
  const m1 = thirdMean(vals.slice(0, thirdLen));
  const m2 = thirdMean(vals.slice(thirdLen, thirdLen * 2));
  const m3 = thirdMean(vals.slice(thirdLen * 2));
  const dMid = m2 - m1;
  const dEnd = m3 - m2;
  const grew = growth > 0 && slopePerMin > 0 && (growth / Math.max(first, 1)) > 0.2;
  const stillRising = vals.length >= 12 && dEnd > 0.6 * Math.max(dMid, 0) && (dEnd / Math.max(m3, 1)) > 0.02;
  const flag = grew
    ? (stillRising
        ? `  <-- GROWTH (thirds +${dMid.toFixed(1)}${unit} then +${dEnd.toFixed(1)}${unit})`
        : `  (decelerating: thirds +${dMid.toFixed(1)}${unit} then +${dEnd.toFixed(1)}${unit})`)
    : '';
  return `${name.padEnd(18)} first5=${first.toFixed(1)}${unit} last5=${last.toFixed(1)}${unit} delta=${growth.toFixed(1)}${unit} slope=${slopePerMin.toFixed(2)}${unit}/min${flag}`;
}

function printTrends(samples, finalP) {
  console.log('\n=== SOAK TRENDS ===');
  console.log(fmtMetric(samples, 'main RSS', (s) => s.mainMb, 'MB'));
  console.log(fmtMetric(samples, 'renderer RSS', (s) => s.rendererMb, 'MB'));
  console.log(fmtMetric(samples, 'renderer anon', (s) => s.rendAnonMb, 'MB'));
  console.log(fmtMetric(samples, 'renderer shmem', (s) => s.rendShmemMb, 'MB'));
  console.log(fmtMetric(samples, 'renderer file', (s) => s.rendFileMb, 'MB'));
  console.log(fmtMetric(samples, 'gpu RSS', (s) => s.gpuMb, 'MB'));
  console.log(fmtMetric(samples, 'sidecar RSS', (s) => s.sidecarMb, 'MB'));
  console.log(fmtMetric(samples, 'main fds', (s) => s.mainFd, ''));
  console.log(fmtMetric(samples, 'sidecar fds', (s) => s.sidecarFd, ''));
  console.log(fmtMetric(samples, 'JS heap used', (s) => s.heapUsedMb, 'MB'));
  console.log(fmtMetric(samples, 'DOM nodes', (s) => s.nodes, ''));
  console.log(fmtMetric(samples, 'JS listeners', (s) => s.listeners, ''));
  console.log(fmtMetric(samples, 'documents', (s) => s.documents, ''));
  console.log(`final snapshot: main=${finalP.mainKb / 1024 | 0}MB renderer=${finalP.rendererKb / 1024 | 0}MB sidecar=${finalP.sidecarKb / 1024 | 0}MB`);
  console.log(`CSV: ${CSV_PATH}`);
}

async function main() {
  console.log(`PharmaCore Electron soak: ${SOAK_MINUTES} min, sampling every ${SAMPLE_MS / 1000}s -> ${CSV_PATH}`);
  const _electron = loadPlaywrightElectron();
  const electronBinary = resolveElectronBinary();
  const pythonExecutable = resolvePythonExecutable();
  const sidecarPort = await allocateFreePort();

  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-soak-'));
  const tempUserData = path.join(tmpRoot, 'userdata');
  fs.mkdirSync(path.join(tmpRoot, 'appdata'), { recursive: true });
  fs.mkdirSync(path.join(tempUserData, 'data'), { recursive: true });
  fs.writeFileSync(
    path.join(tempUserData, 'desktop-config.json'),
    JSON.stringify({ mode: 'local', localPort: sidecarPort }, null, 2),
    'utf-8'
  );

  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  env.APPDATA = path.join(tmpRoot, 'appdata');
  env.LOCALAPPDATA = path.join(tmpRoot, 'localappdata');
  env.PHARMACORE_DATA_DIR = path.join(tempUserData, 'data');
  env.PHARMACORE_DEMO_DATA = '1';
  if (process.env.PHARMACORE_SOAK_MEMTRACE === '1') {
    env.PHARMACORE_MEMTRACE = `${SHOT_DIR}/memtrace.json`;
    env.PHARMACORE_MEMTRACE_SECONDS = String(Math.max(60, SOAK_MINUTES * 60 - 90));
  }
  env.PHARMACORE_PYTHON = pythonExecutable;

  const electronApp = await _electron.launch({
    executablePath: electronBinary,
    args: [DESKTOP_DIR, `--user-data-dir=${tempUserData}`, ...(process.env.PHARMACORE_E2E_NO_SANDBOX === '1' ? ['--no-sandbox'] : [])],
    cwd: DESKTOP_DIR,
    env,
    timeout: 45000,
  });
  const mainPid = electronApp.process()?.pid;
  console.log(`launched: electron main pid=${mainPid}`);

  const page = await electronApp.firstWindow({ timeout: 30000 });
  await page.setViewportSize({ width: 1400, height: 900 });
  page.on('pageerror', (err) => console.log(`[pageerror] ${String(err).slice(0, 200)}`));

  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');

  fs.writeFileSync(CSV_PATH, 'elapsed_s,cycle,main_mb,renderer_mb,gpu_mb,sidecar_mb,main_fd,sidecar_fd,js_heap_used_mb,js_heap_total_mb,nodes,js_listeners,documents,rend_anon_mb,rend_shmem_mb,rend_file_mb\n');

  const startedAt = Date.now();
  let cycle = 0;
  const samples = [];

  const sampler = setInterval(async () => {
    try {
      const p = sampleProcesses(mainPid);
      const { metrics } = await cdp.send('Performance.getMetrics');
      const get = (name) => metrics.find((m) => m.name === name)?.value ?? 0;
      const row = {
        t: Math.round((Date.now() - startedAt) / 1000),
        cycle,
        mainMb: p.mainKb / 1024, rendererMb: p.rendererKb / 1024, gpuMb: p.gpuKb / 1024, sidecarMb: p.sidecarKb / 1024,
        rendAnonMb: (p.rendAnonKb || 0) / 1024, rendShmemMb: (p.rendShmemKb || 0) / 1024, rendFileMb: (p.rendFileKb || 0) / 1024,
        mainFd: p.mainFd, sidecarFd: p.sidecarFd,
        heapUsedMb: get('JSHeapUsedSize') / 1048576, heapTotalMb: get('JSHeapTotalSize') / 1048576,
        nodes: get('Nodes'), listeners: get('JSEventListeners'), documents: get('Documents'),
      };
      samples.push(row);
      fs.appendFileSync(CSV_PATH, `${row.t},${row.cycle},${row.mainMb.toFixed(1)},${row.rendererMb.toFixed(1)},${row.gpuMb.toFixed(1)},${row.sidecarMb.toFixed(1)},${row.mainFd},${row.sidecarFd},${row.heapUsedMb.toFixed(2)},${row.heapTotalMb.toFixed(2)},${row.nodes},${row.listeners},${row.documents},${(row.rendAnonMb||0).toFixed(1)},${(row.rendShmemMb||0).toFixed(1)},${(row.rendFileMb||0).toFixed(1)}\n`);
      console.log(`[sample] t=${row.t}s cyc=${row.cycle} main=${row.mainMb.toFixed(0)}MB rend=${row.rendererMb.toFixed(0)}MB gpu=${row.gpuMb.toFixed(0)}MB side=${row.sidecarMb.toFixed(0)}MB fd=${row.mainFd}/${row.sidecarFd} heap=${row.heapUsedMb.toFixed(1)}MB nodes=${row.nodes} listeners=${row.listeners}`);
    } catch (err) {
      console.log(`[sample-error] ${String(err).slice(0, 160)}`);
    }
  }, SAMPLE_MS);

  try {
    // Login
    await page.locator('#login-username').waitFor({ state: 'visible', timeout: 30000 });
    await page.locator('#login-username').fill('admin');
    await page.locator('#login-password').fill('admin123');
    await page.locator('button[type="submit"]').first().click();
    await page.locator('aside nav').waitFor({ state: 'visible', timeout: 30000 });
    console.log('logged in');

    // Open a shift (needed for POS sales). Wait for the shifts page to actually
    // render first: at compressed pacing the button count can race the render and
    // silently skip the open, leaving POS sales blocked with no open shift.
    await navigateSidebar(page, 'shifts');
    const openBtn = page.locator('#main-content button').filter({ hasText: /(فتح الشفت|Open shift)/ }).first();
    const openState = page.locator('#main-content').filter({ hasText: /(الشفت مفتوح|Shift is open)/ }).first();
    await openBtn.or(openState).waitFor({ state: 'visible', timeout: 15000 });
    if (await openBtn.isVisible().catch(() => false)) {
      await page.locator('#main-content input[inputmode="decimal"]').first().fill('500');
      await openBtn.click();
      await openState.waitFor({ state: 'visible', timeout: 15000 });
    }
    console.log('shift open');

    await enableSharedDeviceMode(page);
    console.log('shared-device mode on (for lock/unlock cycles)');

    const items = ['أوجمنتين', 'بنادول', 'كومتريكس'];
    // Page rotation can be narrowed for leak bisection: PHARMACORE_SOAK_NAV_PAGES=pos,reports
    const navPages = (process.env.PHARMACORE_SOAK_NAV_PAGES || 'dashboard,medicines,inventory,reports,settings').split(',').map((p) => p.trim()).filter(Boolean);
    const deadline = startedAt + SOAK_MINUTES * 60_000;
    let errors = 0;
    let consecErrors = 0;

    // Cycle phases can be narrowed for leak bisection: PHARMACORE_SOAK_PHASES=nav,sale,idle,lock
    const phases = new Set((process.env.PHARMACORE_SOAK_PHASES || 'nav,sale,idle,lock').split(',').map((p) => p.trim()).filter(Boolean));
    console.log(`soak phases: ${[...phases].join(', ')}`);

    // Leak-bisect knob: kill every CSS animation/transition before cycling.
    // If growth stops with this on, running animations/transitions are the retainer.
    if (process.env.PHARMACORE_SOAK_DISABLE_ANIM === '1') {
      await page.addStyleTag({ content: '*,*::before,*::after{transition:none!important;animation:none!important;-webkit-transition:none!important;-webkit-animation:none!important}' });
      console.log('animations/transitions disabled (PHARMACORE_SOAK_DISABLE_ANIM=1)');
    }
    console.log(`nav mode: ${process.env.PHARMACORE_SOAK_NAV_MODE || 'spa'}`);

    while (Date.now() < deadline) {
      cycle += 1;
      try {
        // 2-3 page navigations
        if (phases.has('nav')) {
          const pagesThisCycle = [navPages[cycle % navPages.length], navPages[(cycle + 2) % navPages.length]];
          for (const pid of pagesThisCycle) await navigateSidebar(page, pid);
        }
        // one POS sale
        if (phases.has('sale')) await doPosSale(page, items[cycle % items.length]);
        // idle every 3rd cycle
        if (phases.has('idle') && cycle % 3 === 0) await sleep(15_000);
        // lock/unlock every 10th cycle
        if (phases.has('lock') && cycle % 10 === 0) {
          try {
            await doLockUnlock(page);
            console.log(`[cycle ${cycle}] lock/unlock ok`);
          } catch (err) {
            console.log(`[cycle ${cycle}] lock/unlock failed (recovering): ${String(err).slice(0, 140)}`);
            await recoverUi(page).catch((e) => console.log(`[recover] failed: ${String(e).slice(0, 120)}`));
          }
        }
        if (cycle % 5 === 0) console.log(`[cycle ${cycle}] done, t=${Math.round((Date.now() - startedAt) / 1000)}s`);
        if (cycle === 5 && HEAP_SNAPSHOTS) {
          try { await captureHeapSnapshot(page, `${SHOT_DIR}/heap-cycle5.heapsnapshot`); }
          catch (e) { console.log(`[heap] early snapshot failed: ${String(e).slice(0, 120)}`); }
        }
        consecErrors = 0;
      } catch (err) {
        errors += 1;
        consecErrors += 1;
        console.log(`[cycle ${cycle}] error (recovering): ${String(err).slice(0, 160)}`);
        await page.screenshot({ path: `${SHOT_DIR}/soak-err-${cycle}.png` }).catch(() => {});
        if (consecErrors >= 8) throw new Error(`too many consecutive cycle errors (${consecErrors}, ${errors} total)`);
        await recoverUi(page).catch((e) => console.log(`[recover] failed: ${String(e).slice(0, 120)}`));
      }
    }
  } finally {
    clearInterval(sampler);
  }

  // Late heap snapshot: diff against the cycle-5 one to name retained objects
  if (HEAP_SNAPSHOTS) {
    try { await captureHeapSnapshot(page, `${SHOT_DIR}/heap-final.heapsnapshot`); }
    catch (e) { console.log(`[heap] final snapshot failed: ${String(e).slice(0, 120)}`); }
  }

  // Final sample after the last cycle
  const finalP = sampleProcesses(mainPid);
  console.log(`soak complete: ${cycle} cycles in ${Math.round((Date.now() - startedAt) / 1000)}s`);
  printTrends(samples, finalP);

  await electronApp.close().catch(() => {});
  process.exit(0);
}

// ---- no-CDP stdin-driven soak ------------------------------------------------------------------
// Leak-bisection driver: launches Electron directly, attaches CDP ONLY to log in, detaches,
// then cycles pages through the app's own pharmacore:navigate channel via stdin lines written
// to the main process. With zero inspector sessions attached during cycling, any remaining
// renderer growth is app-side; if growth vanishes, the leak was CDP pinning, not the app.

async function waitForDebugPort(port, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) return;
    } catch { /* not up yet */ }
    await sleep(500);
  }
  throw new Error(`debug port ${port} did not come up`);
}

function loadPlaywrightModule() {
  const candidates = [
    () => require('playwright-core'),
    () => require('playwright'),
    () => require(path.join(REPO_ROOT, 'frontend', 'node_modules', 'playwright-core')),
    () => require(path.join(REPO_ROOT, 'frontend', 'node_modules', 'playwright')),
  ];
  for (const load of candidates) {
    try { const mod = load(); if (mod && mod.chromium) return mod; } catch { /* try next */ }
  }
  throw new Error('playwright not found');
}

async function runStdinSoak() {
  const { spawn } = await import('node:child_process');
  console.log(`PharmaCore Electron soak [stdin nav driver, no CDP during cycling]: ${SOAK_MINUTES} min, sampling every ${SAMPLE_MS / 1000}s -> ${CSV_PATH}`);
  const electronBinary = resolveElectronBinary();
  const pythonExecutable = resolvePythonExecutable();
  const sidecarPort = await allocateFreePort();

  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-soak-'));
  const tempUserData = path.join(tmpRoot, 'userdata');
  fs.mkdirSync(path.join(tmpRoot, 'appdata'), { recursive: true });
  fs.mkdirSync(path.join(tempUserData, 'data'), { recursive: true });
  fs.writeFileSync(
    path.join(tempUserData, 'desktop-config.json'),
    JSON.stringify({ mode: 'local', localPort: sidecarPort }, null, 2),
    'utf-8'
  );

  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  env.APPDATA = path.join(tmpRoot, 'appdata');
  env.LOCALAPPDATA = path.join(tmpRoot, 'localappdata');
  env.PHARMACORE_DATA_DIR = path.join(tempUserData, 'data');
  env.PHARMACORE_DEMO_DATA = '1';
  if (process.env.PHARMACORE_SOAK_MEMTRACE === '1') {
    env.PHARMACORE_MEMTRACE = `${SHOT_DIR}/memtrace.json`;
    env.PHARMACORE_MEMTRACE_SECONDS = String(Math.max(60, SOAK_MINUTES * 60 - 90));
  }
  env.PHARMACORE_PYTHON = pythonExecutable;
  env.PHARMACORE_SOAK_STDIN_NAV = '1';

  const debugPort = 9333;
  const child = spawn(
    electronBinary,
    [DESKTOP_DIR, `--user-data-dir=${tempUserData}`, `--remote-debugging-port=${debugPort}`, ...(process.env.PHARMACORE_E2E_NO_SANDBOX === '1' ? ['--no-sandbox'] : [])],
    { cwd: DESKTOP_DIR, env, stdio: ['pipe', 'inherit', 'inherit'] }
  );
  const mainPid = child.pid;
  console.log(`launched: electron main pid=${mainPid} (debug port ${debugPort} for setup only)`);

  try {
    await waitForDebugPort(debugPort, 60000);
    const { chromium } = loadPlaywrightModule();
    const browser = await chromium.connectOverCDP(`http://127.0.0.1:${debugPort}`);
    let page = null;
    const pageDeadline = Date.now() + 30000;
    while (!page && Date.now() < pageDeadline) {
      page = browser.contexts()[0]?.pages()[0] || null;
      if (!page) await sleep(500);
    }
    if (!page) throw new Error('no app page target on debug port');
    await page.locator('#login-username').waitFor({ state: 'visible', timeout: 60000 });
    await page.locator('#login-username').fill('admin');
    await page.locator('#login-password').fill('admin123');
    await page.locator('button[type="submit"]').first().click();
    await page.locator('aside nav').waitFor({ state: 'visible', timeout: 30000 });
    console.log('logged in (temporary CDP setup session)');
    if (process.env.PHARMACORE_SOAK_DISABLE_ANIM === '1') {
      await page.addStyleTag({ content: '*,*::before,*::after{transition:none!important;animation:none!important;-webkit-transition:none!important;-webkit-animation:none!important}' });
      console.log('animations/transitions disabled (PHARMACORE_SOAK_DISABLE_ANIM=1)');
    }
    await browser.close();
    console.log('CDP detached: cycling with zero inspector sessions attached');

    const navPages = (process.env.PHARMACORE_SOAK_NAV_PAGES || 'dashboard,medicines,inventory,reports,settings').split(',').map((p) => p.trim()).filter(Boolean);
    fs.writeFileSync(CSV_PATH, 'elapsed_s,cycle,main_mb,renderer_mb,gpu_mb,sidecar_mb,main_fd,sidecar_fd,js_heap_used_mb,js_heap_total_mb,nodes,js_listeners,documents,rend_anon_mb,rend_shmem_mb,rend_file_mb\n');

    const startedAt = Date.now();
    let cycle = 0;
    const samples = [];
    const sampler = setInterval(() => {
      try {
        const p = sampleProcesses(mainPid);
        const row = {
          t: Math.round((Date.now() - startedAt) / 1000),
          cycle,
          mainMb: p.mainKb / 1024, rendererMb: p.rendererKb / 1024, gpuMb: p.gpuKb / 1024, sidecarMb: p.sidecarKb / 1024,
          rendAnonMb: (p.rendAnonKb || 0) / 1024, rendShmemMb: (p.rendShmemKb || 0) / 1024, rendFileMb: (p.rendFileKb || 0) / 1024,
          mainFd: p.mainFd, sidecarFd: p.sidecarFd,
          heapUsedMb: 0, heapTotalMb: 0, nodes: 0, listeners: 0, documents: 0,
        };
        samples.push(row);
        fs.appendFileSync(CSV_PATH, `${row.t},${row.cycle},${row.mainMb.toFixed(1)},${row.rendererMb.toFixed(1)},${row.gpuMb.toFixed(1)},${row.sidecarMb.toFixed(1)},${row.mainFd},${row.sidecarFd},0,0,0,0,0,${row.rendAnonMb.toFixed(1)},${row.rendShmemMb.toFixed(1)},${row.rendFileMb.toFixed(1)}\n`);
        console.log(`[sample] t=${row.t}s cyc=${row.cycle} main=${row.mainMb.toFixed(0)}MB rend=${row.rendererMb.toFixed(0)}MB gpu=${row.gpuMb.toFixed(0)}MB side=${row.sidecarMb.toFixed(0)}MB fd=${row.mainFd}/${row.sidecarFd}`);
      } catch (err) {
        console.log(`[sample-error] ${String(err).slice(0, 160)}`);
      }
    }, SAMPLE_MS);

    const deadline = startedAt + SOAK_MINUTES * 60_000;
    try {
      while (Date.now() < deadline) {
        cycle += 1;
        const pagesThisCycle = [navPages[cycle % navPages.length], navPages[(cycle + 2) % navPages.length]];
        for (const pid of pagesThisCycle) {
          child.stdin.write(`nav ${pid}\n`);
          await sleep(900 * SCALE);
        }
        if (cycle % 5 === 0) console.log(`[cycle ${cycle}] done, t=${Math.round((Date.now() - startedAt) / 1000)}s`);
      }
    } finally {
      clearInterval(sampler);
    }

    const finalP = sampleProcesses(mainPid);
    console.log(`soak complete: ${cycle} cycles in ${Math.round((Date.now() - startedAt) / 1000)}s`);

    // Optional: re-attach CDP AFTER the soak for a single heap snapshot. The run itself
    // stays CDP-free, so any detached DOM subtrees in the snapshot are app-side survivors,
    // not inspector pins. PHARMACORE_SOAK_END_HEAP=1 -> <SHOT_DIR>/end.heapsnapshot
    if (process.env.PHARMACORE_SOAK_END_HEAP === '1') {
      try {
        const { chromium } = loadPlaywrightModule();
        const browser = await chromium.connectOverCDP(`http://127.0.0.1:${debugPort}`);
        const endPage = browser.contexts()[0]?.pages()[0];
        if (endPage) {
          const session = await endPage.context().newCDPSession(endPage);
          await session.send('HeapProfiler.enable');
          const out = `${SHOT_DIR}/end.heapsnapshot`;
          fs.writeFileSync(out, '');
          session.on('HeapProfiler.addHeapSnapshotChunk', (c) => fs.appendFileSync(out, c.chunk));
          await session.send('HeapProfiler.takeHeapSnapshot', { reportProgress: false });
          console.log(`[end-heap] snapshot -> ${out} (${(fs.statSync(out).size / 1e6).toFixed(1)}MB)`);
        }
        await browser.close();
      } catch (err) {
        console.log(`[end-heap] failed: ${String(err).slice(0, 160)}`);
      }
    }

    printTrends(samples, finalP);
  } finally {
    child.kill('SIGTERM');
  }
  process.exit(0);
}

const NAV_DRIVER = process.env.PHARMACORE_SOAK_NAV_DRIVER || 'playwright';
console.log(`nav driver: ${NAV_DRIVER}`);
const boot = NAV_DRIVER === 'stdin' ? runStdinSoak : main;
boot().catch((err) => {
  console.error(`SOAK FAILED: ${err?.stack || err}`);
  process.exit(1);
});
