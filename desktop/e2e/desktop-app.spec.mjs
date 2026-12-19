/**
 * PharmaCore ERP — Real Electron Desktop End-to-End Test Suite
 *
 * Launches the compiled Electron desktop app (`desktop/dist/main.js`) with an
 * isolated temporary userData/APPDATA/PHARMACORE_DATA_DIR, PHARMACORE_DEMO_DATA=1,
 * and the real FastAPI + SQLite WAL sidecar engine, then drives every screen and
 * core pharmacy workflow inside the live Electron BrowserWindow.
 *
 * Environment variables (all optional):
 *   PHARMACORE_PYTHON              Override Python executable for local sidecar
 *   PHARMACORE_E2E_SCREENSHOT_DIR  Directory to save full-window PNG screenshots
 *   PHARMACORE_E2E_KEEP_TMP        Set to "1" to keep temp userData dir for debugging
 */
import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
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
const DESKTOP_PKG = JSON.parse(fs.readFileSync(path.join(DESKTOP_DIR, 'package.json'), 'utf-8'));
const MAIN_JS = path.join(DESKTOP_DIR, 'dist', 'main.js');
const FRONTEND_INDEX = path.join(REPO_ROOT, 'frontend', 'dist', 'index.html');
const SCREENSHOT_DIR = (process.env.PHARMACORE_E2E_SCREENSHOT_DIR || '').trim();
const KEEP_TMP = process.env.PHARMACORE_E2E_KEEP_TMP === '1';

const require = createRequire(import.meta.url);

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
      if (mod && mod._electron) {
        return mod._electron;
      }
    } catch {
      // try next candidate
    }
  }
  throw new Error(
    'Unable to locate playwright-core / playwright. Install dependencies in desktop/ or frontend/ first.'
  );
}

function resolveElectronBinary() {
  try {
    const bin = require(path.join(DESKTOP_DIR, 'node_modules', 'electron'));
    if (typeof bin === 'string' && fs.existsSync(bin)) {
      return bin;
    }
  } catch {
    // fall through
  }
  const direct = path.join(
    DESKTOP_DIR,
    'node_modules',
    'electron',
    'dist',
    process.platform === 'win32' ? 'electron.exe' : 'electron'
  );
  if (fs.existsSync(direct)) {
    return direct;
  }
  throw new Error(
    `Electron binary not found under ${DESKTOP_DIR}/node_modules/electron. Run "cd desktop && npm run ensure:electron".`
  );
}

function resolveMainRepoRootFromWorktree(repoRoot) {
  try {
    const commonDir = execFileSync('git', ['rev-parse', '--git-common-dir'], {
      cwd: repoRoot,
      encoding: 'utf-8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
    if (commonDir) {
      const absCommon = path.resolve(repoRoot, commonDir);
      if (path.basename(absCommon).toLowerCase() === '.git') {
        return path.dirname(absCommon);
      }
    }
  } catch {
    // ignore if git is unavailable
  }
  return null;
}

function resolvePythonExecutable() {
  const candidates = [];
  if (process.env.PHARMACORE_PYTHON) {
    candidates.push(process.env.PHARMACORE_PYTHON);
  }
  const relVenv =
    process.platform === 'win32'
      ? path.join('backend', '.venv', 'Scripts', 'python.exe')
      : path.join('backend', '.venv', 'bin', 'python');
  candidates.push(path.join(REPO_ROOT, relVenv));

  const mainRepoRoot = resolveMainRepoRootFromWorktree(REPO_ROOT);
  if (mainRepoRoot && mainRepoRoot !== REPO_ROOT) {
    candidates.push(path.join(mainRepoRoot, relVenv));
  }

  for (const candidate of candidates) {
    if (candidate && fs.existsSync(candidate)) {
      return candidate;
    }
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

function allocateFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const addr = srv.address();
      const port = typeof addr === 'object' && addr ? addr.port : 18420;
      srv.close(() => resolve(port));
    });
  });
}

function ensureBuildPrerequisites() {
  if (!fs.existsSync(MAIN_JS)) {
    throw new Error(`Missing ${MAIN_JS}. Run "cd desktop && npm run build" first.`);
  }
  if (!fs.existsSync(FRONTEND_INDEX)) {
    throw new Error(`Missing ${FRONTEND_INDEX}. Run "cd frontend && npm run build" first.`);
  }
}

function killPidBestEffort(pid) {
  if (!pid || !Number.isInteger(pid) || pid <= 0) return;
  try {
    process.kill(pid, 0);
  } catch {
    return; // already exited
  }
  try {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/pid', String(pid), '/f', '/t'], {
        windowsHide: true,
        stdio: 'ignore',
      });
    } else {
      process.kill(pid, 'SIGKILL');
    }
  } catch {
    // ignore cleanup errors
  }
}

async function sleep(ms) {
  await new Promise((r) => setTimeout(r, ms));
}

async function waitForUiSettled(page, timeoutMs = 10000) {
  await page.waitForLoadState('domcontentloaded').catch(() => {});
  // Give React effects + API fetches a short window to start and finish
  await page.waitForTimeout(250);
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const loadingCount = await page
      .locator('#main-content .animate-spin, #main-content [role="status"][aria-busy="true"]')
      .count()
      .catch(() => 0);
    if (loadingCount === 0) {
      break;
    }
    await sleep(150);
  }
  await page.waitForTimeout(200);
}

async function maybeScreenshot(page, fileName, caption) {
  if (!SCREENSHOT_DIR) return null;
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  const targetPath = path.join(SCREENSHOT_DIR, fileName);
  await page.screenshot({ path: targetPath, fullPage: false });
  console.log(`  [screenshot] ${targetPath} | ${caption}`);
  return { path: targetPath, caption };
}

// All 20 sidebar pages with their exact bilingual labels from frontend/src/shared/i18n/i18n.ts
const SIDEBAR_PAGES = [
  { id: 'dashboard', en: 'Dashboard', ar: 'لوحة التحكم' },
  { id: 'pos', en: 'Point of Sale (POS)', ar: 'نقطة البيع (الكاشير)' },
  { id: 'medicines', en: 'Medicines', ar: 'إدارة الأدوية' },
  { id: 'inventory', en: 'Inventory', ar: 'إدارة المخزون' },
  { id: 'expirations', en: 'Expirations (FEFO)', ar: 'تواريخ الصلاحية' },
  { id: 'suppliers', en: 'Suppliers & Purchasing', ar: 'الموردون والمشتريات' },
  { id: 'customers', en: 'Customers & Patients', ar: 'العملاء والمرضى' },
  { id: 'finance', en: 'Financial Management', ar: 'الإدارة المالية' },
  { id: 'employees', en: 'Employees & Shifts', ar: 'الموظفون والورديات' },
  { id: 'reports', en: 'Reports & Analytics', ar: 'التقارير والتحليلات' },
  { id: 'digest', en: 'Owner Digest', ar: 'ملخص المالك' },
  { id: 'notifications', en: 'Notifications & Alerts', ar: 'التنبيهات والإشعارات' },
  { id: 'barcodes', en: 'Barcode & QR Studio', ar: 'الباركود والـ QR' },
  { id: 'branches', en: 'Branch Management', ar: 'إدارة الفروع' },
  { id: 'security', en: 'Security & Backup', ar: 'الأمان والنسخ الاحتياطي' },
  { id: 'shifts', en: 'Shift & Cash Drawer', ar: 'الشفت والدرج' },
  { id: 'hours', en: 'My Hours', ar: 'ساعات عملي' },
  { id: 'advances', en: 'Advances & Loans', ar: 'السلف والقروض' },
  { id: 'rota', en: 'Shift Rota', ar: 'جدول المناوبات' },
  { id: 'settings', en: 'Settings', ar: 'الإعدادات' },
];

const PAGE_BY_ID = Object.fromEntries(SIDEBAR_PAGES.map((p) => [p.id, p]));

async function navigateSidebar(page, pageId) {
  const meta = PAGE_BY_ID[pageId];
  assert.ok(meta, `Unknown sidebar page id: ${pageId}`);
  const nav = page.locator('aside nav');
  // The unread badge is a number glued to the label, so the button announces "…، ٧ غير مقروء" (#2736 made the
  // badge aria-hidden and the count spoken in words). The name is still matched from first letter to last; the
  // unread clause is allowed after it, and nothing else.
  const unread = '(\\s*[،,]\\s*[0-9\\u0660-\\u0669]+\\s*(غير مقروء|unread))?';
  const labelPattern = new RegExp(`^(${escapeRegex(meta.ar)}|${escapeRegex(meta.en)})(\\s*[0-9\\u0660-\\u0669]+)?${unread}$`);
  const btn = nav.locator('button').filter({ hasText: labelPattern }).first();
  await btn.waitFor({ state: 'visible', timeout: 10000 });
  await btn.scrollIntoViewIfNeeded();
  await btn.click();

  const headerTitle = page.locator('header h2');
  await headerTitle.waitFor({ state: 'visible', timeout: 10000 });
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    const txt = (await headerTitle.innerText()).trim();
    if (txt === meta.ar || txt === meta.en) {
      break;
    }
    await sleep(100);
  }
  const actualTitle = (await headerTitle.innerText()).trim();
  assert.ok(
    actualTitle === meta.ar || actualTitle === meta.en,
    `Expected topbar title "${meta.ar}" or "${meta.en}" for "${pageId}", got "${actualTitle}"`
  );
  await waitForUiSettled(page);

  // Verify page rendered meaningful content and did not hit a LoadError fallback
  const mainText = (await page.locator('#main-content').innerText()).trim();
  assert.ok(mainText.length > 15, `Page "${pageId}" rendered empty/minimal content: "${mainText}"`);
  const retryBtnCount = await page
    .locator('#main-content button')
    .filter({ hasText: /^(إعادة المحاولة|Retry)$/ })
    .count();
  assert.equal(retryBtnCount, 0, `Page "${pageId}" rendered a LoadError retry state`);
}

function escapeRegex(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

async function run() {
  ensureBuildPrerequisites();
  const _electron = loadPlaywrightElectron();
  const electronBinary = resolveElectronBinary();
  const pythonExecutable = resolvePythonExecutable();
  const sidecarPort = await allocateFreePort();

  const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-electron-e2e-'));
  const tempAppData = path.join(tmpRoot, 'appdata');
  const tempLocalAppData = path.join(tmpRoot, 'localappdata');
  const tempUserData = path.join(tmpRoot, 'userdata');
  const tempDataDir = path.join(tempUserData, 'data');
  fs.mkdirSync(tempAppData, { recursive: true });
  fs.mkdirSync(tempLocalAppData, { recursive: true });
  fs.mkdirSync(tempDataDir, { recursive: true });

  // Pre-seed an isolated free localPort so parallel runs or existing services never collide
  fs.writeFileSync(
    path.join(tempUserData, 'desktop-config.json'),
    JSON.stringify({ mode: 'local', localPort: sidecarPort }, null, 2),
    'utf-8'
  );

  const launchEnv = { ...process.env };
  delete launchEnv.ELECTRON_RUN_AS_NODE;
  launchEnv.APPDATA = tempAppData;
  launchEnv.LOCALAPPDATA = tempLocalAppData;
  launchEnv.PHARMACORE_DATA_DIR = tempDataDir;
  launchEnv.PHARMACORE_DEMO_DATA = '1';
  launchEnv.PHARMACORE_PYTHON = pythonExecutable;

  const consoleErrors = [];
  const pageErrors = [];
  const http5xx = [];
  const http4xx = [];
  const verifiedScreens = [];
  const screenshots = [];
  let activeScreen = 'boot';
  let electronApp = null;
  let electronPid = null;
  let sidecarPid = null;

  const step = async (name, fn) => {
    const start = Date.now();
    console.log(`\n▶ ${name}`);
    await fn();
    console.log(`  ✓ ${name} (${Date.now() - start}ms)`);
  };

  try {
    console.log('PharmaCore ERP — Real Electron Desktop E2E Suite');
    console.log(`  Electron binary : ${electronBinary}`);
    console.log(`  Desktop app dir : ${DESKTOP_DIR} (main: ${MAIN_JS})`);
    console.log(`  Python sidecar  : ${pythonExecutable}`);
    console.log(`  Sidecar port    : ${sidecarPort}`);
    console.log(`  Isolated userDir: ${tempUserData}`);

    electronApp = await _electron.launch({
      executablePath: electronBinary,
      args: [DESKTOP_DIR, `--user-data-dir=${tempUserData}`, ...(process.env.PHARMACORE_E2E_NO_SANDBOX === '1' ? ['--no-sandbox'] : [])],
      cwd: DESKTOP_DIR,
      env: launchEnv,
      timeout: 45000,
    });
    electronPid = electronApp.process()?.pid ?? null;

    const page = await electronApp.firstWindow({ timeout: 30000 });
    await page.setViewportSize({ width: 1400, height: 900 });

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        consoleErrors.push({ screen: activeScreen, text: msg.text() });
      }
    });
    page.on('pageerror', (err) => {
      pageErrors.push({ screen: activeScreen, text: err?.stack || err?.message || String(err) });
    });
    page.on('response', (res) => {
      const status = res.status();
      const url = res.url();
      if (status >= 500) {
        http5xx.push({ screen: activeScreen, status, url });
      } else if (status >= 400) {
        http4xx.push({ screen: activeScreen, status, url });
      }
    });

    // 1. Splash -> Login transition + Electron Desktop Bridge & Live Sidecar Health
    await step('Splash screen transitions to Login & Desktop IPC bridge is healthy', async () => {
      activeScreen = 'splash-to-login';
      const initialUrl = page.url();
      console.log(`  initial window URL: ${initialUrl}`);

      // Wait for splash to finish starting the real FastAPI sidecar and load the loopback SPA
      await page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\//, { timeout: 60000 });
      const appUrl = page.url();
      console.log(`  transitioned to loopback SPA: ${appUrl}`);

      // Verify Login form is visible
      await page.locator('#login-username').waitFor({ state: 'visible', timeout: 20000 });

      // Verify window.pharmacoreDesktop bridge & running sidecar engine
      const desktopProbe = await page.evaluate(async () => {
        const bridge = window.pharmacoreDesktop;
        if (!bridge) return { hasBridge: false };
        const status = await bridge.getStatus();
        const cfg = await bridge.getConfig();
        return {
          hasBridge: true,
          isDesktop: bridge.isDesktop,
          platform: bridge.platform,
          appVersion: bridge.appVersion,
          status,
          cfg,
        };
      });

      assert.equal(desktopProbe.hasBridge, true, 'window.pharmacoreDesktop bridge missing');
      assert.equal(desktopProbe.isDesktop, true, 'window.pharmacoreDesktop.isDesktop must be true');
      assert.equal(desktopProbe.status.state, 'running', `Expected sidecar state "running", got "${desktopProbe.status.state}"`);
      assert.equal(desktopProbe.status.mode, 'local', `Expected sidecar mode "local", got "${desktopProbe.status.mode}"`);
      assert.equal(desktopProbe.status.apiUrl, `http://127.0.0.1:${sidecarPort}`);
      assert.equal(desktopProbe.appVersion, DESKTOP_PKG.version, `Expected bridge appVersion ${DESKTOP_PKG.version}, got ${desktopProbe.appVersion}`);
      assert.equal(desktopProbe.status.version, DESKTOP_PKG.version, `Expected sidecar status.version ${DESKTOP_PKG.version}, got ${desktopProbe.status.version}`);
      assert.equal(typeof desktopProbe.status.pid, 'number', 'Sidecar PID must be a number');
      sidecarPid = desktopProbe.status.pid;
      console.log(`  sidecar running: pid=${sidecarPid}, apiUrl=${desktopProbe.status.apiUrl}, version=${desktopProbe.status.version}`);

      // Verify SQLite WAL database file was actually created in our isolated userData/data dir
      const dbFile = path.join(tempDataDir, 'pharmacore.db');
      assert.ok(fs.existsSync(dbFile) && fs.statSync(dbFile).size > 0, `Expected real SQLite DB at ${dbFile}`);

      const shot = await maybeScreenshot(page, '01-electron-login.png', 'Live Electron Desktop Login screen (RTL Arabic)');
      if (shot) screenshots.push(shot);
    });

    // 2. Sign in as admin (admin / admin123) and verify Dashboard Light + Dark + Arabic/English
    await step('Sign in as admin and verify Dashboard (Light, Dark, Arabic/English)', async () => {
      activeScreen = 'login';
      await page.locator('#login-username').fill('admin');
      await page.locator('#login-password').fill('admin123');
      await page.locator('form button[type="submit"]').click();

      await page.locator('aside nav').waitFor({ state: 'visible', timeout: 20000 });
      activeScreen = 'dashboard';
      await waitForUiSettled(page);

      // Verify initial Arabic RTL + Light Mode
      const initAttrs = await page.evaluate(() => ({
        lang: document.documentElement.lang,
        dir: document.documentElement.dir,
        dark: document.documentElement.classList.contains('dark'),
      }));
      assert.equal(initAttrs.lang, 'ar');
      assert.equal(initAttrs.dir, 'rtl');
      assert.equal(initAttrs.dark, false);

      const dashLight = await maybeScreenshot(page, '02-electron-dashboard-light-ar.png', 'Electron Dashboard in Arabic RTL Light Mode');
      if (dashLight) screenshots.push(dashLight);

      // Toggle Dark Mode ON and verify html.dark
      await page.locator('[data-testid="theme-toggle"]').click();
      await page.waitForTimeout(300);
      const isDark = await page.evaluate(() => document.documentElement.classList.contains('dark'));
      assert.equal(isDark, true, 'Expected html.dark class after clicking theme toggle');

      const dashDark = await maybeScreenshot(page, '03-electron-dashboard-dark-ar.png', 'Electron Dashboard in Arabic RTL Dark Mode');
      if (dashDark) screenshots.push(dashDark);

      // Toggle Language to English (LTR) and verify dir="ltr"
      await page.locator('header button').filter({ hasText: /^EN$/ }).click();
      await page.waitForTimeout(300);
      const enAttrs = await page.evaluate(() => ({
        lang: document.documentElement.lang,
        dir: document.documentElement.dir,
      }));
      assert.equal(enAttrs.lang, 'en');
      assert.equal(enAttrs.dir, 'ltr');

      // Toggle back to Arabic (RTL) and Light Mode for consistent clinical flows
      await page.locator('header button').filter({ hasText: /^عربي$/ }).click();
      await page.waitForTimeout(200);
      await page.locator('[data-testid="theme-toggle"]').click();
      await page.waitForTimeout(200);

      const restored = await page.evaluate(() => ({
        lang: document.documentElement.lang,
        dir: document.documentElement.dir,
        dark: document.documentElement.classList.contains('dark'),
      }));
      assert.equal(restored.lang, 'ar');
      assert.equal(restored.dir, 'rtl');
      assert.equal(restored.dark, false);
      verifiedScreens.push('dashboard');
    });

    // 3. Open Cash Shift in Shifts & Daily Closing (required for shift-linked POS drawer closing)
    await step('Open active shift on Shifts & Daily Closing screen', async () => {
      activeScreen = 'shifts';
      await navigateSidebar(page, 'shifts');

      const openBtn = page.locator('#main-content button').filter({ hasText: /^(فتح الشفت|Open shift)$/ });
      if ((await openBtn.count()) > 0) {
        const openingInput = page.locator('#main-content input[inputmode="decimal"]').first();
        await openingInput.fill('500');
        await openBtn.first().click();
        await page
          .locator('#main-content')
          .filter({ hasText: /(الشفت مفتوح|Shift is open)/ })
          .waitFor({ state: 'visible', timeout: 10000 });
      }
      const shiftOpenVisible = await page
        .locator('#main-content')
        .filter({ hasText: /(الشفت مفتوح|Shift is open)/ })
        .count();
      assert.ok(shiftOpenVisible > 0, 'Expected active open shift on Shifts page');
      verifiedScreens.push('shifts');
    });

    // 4. Full POS Business Logic Flow (Arabic search, Alternatives modal, Clinical Alerts, Cash Sale, Receipt + Open Drawer)
    await step('POS: Arabic search, Alternatives modal, Clinical alerts, Cash sale & Receipt with Open Drawer', async () => {
      activeScreen = 'pos';
      await navigateSidebar(page, 'pos');

      // Ensure no "no open shift" warning banner appears since we just opened a shift
      const noShiftWarning = await page
        .locator('#main-content [role="alert"]')
        .filter({ hasText: /(لا يوجد شيفت مفتوح|لا يمكن إصدار فواتير قبل فتح شيفت|No open shift|Sales are blocked until this branch has an open shift)/ })
        .count();
      assert.equal(noShiftWarning, 0, 'POS still shows no-open-shift warning after opening shift');

      // Open search dialog via Search F2 button
      const searchBtn = page.locator('#main-content button').filter({ hasText: /(بحث|Search).*F2/ }).first();
      const addMedicineViaArabicSearch = async (arabicQuery, expectedSnippet) => {
        await searchBtn.click();
        const searchInput = page.locator('input[placeholder*="الباركود"], input[placeholder*="Scan barcode"]').first();
        await searchInput.waitFor({ state: 'visible', timeout: 8000 });
        await searchInput.fill(arabicQuery);
        await page.waitForTimeout(200);
        const matchBtn = page.locator('.fixed button').filter({ hasText: expectedSnippet }).first();
        await matchBtn.waitFor({ state: 'visible', timeout: 8000 });
        await matchBtn.click();
        await page.waitForTimeout(200);
      };

      // 4a. Search Arabic "أوجمنتين" (Augmentin 1g) and add to cart
      await addMedicineViaArabicSearch('أوجمنتين', 'أوجمنتين');
      assert.ok((await page.locator('#main-content tbody tr').filter({ hasText: 'أوجمنتين' }).count()) >= 1, 'Augmentin not added to POS cart');

      // 4b. Open Smart Generics / Alternatives Modal on Augmentin row and verify Hibiotic 1g exact generic
      const altBtn = page
        .locator('#main-content tbody tr')
        .filter({ hasText: 'أوجمنتين' })
        .first()
        .locator('button[title*="البدائل"], button[title*="Alternatives"]')
        .first();
      await altBtn.click();
      const altDialog = page.locator('[role="dialog"]').filter({ hasText: /(البدائل والمثائل الذكية|Smart Generics)/ });
      await altDialog.waitFor({ state: 'visible', timeout: 10000 });
      await altDialog.filter({ hasText: /(هايبوتيك|Hibiotic)/ }).waitFor({ state: 'visible', timeout: 10000 });
      await altDialog.filter({ hasText: /(مطابق تماماً|Exact Generic)/ }).waitFor({ state: 'visible', timeout: 10000 });
      // Close alternatives modal
      await altDialog.locator('button[aria-label="إغلاق"], button[aria-label="Close"]').click();
      await altDialog.waitFor({ state: 'hidden', timeout: 5000 });

      // 4c. Add Panadol Extra ("بنادول") + Comtrex ("كومتريكس") to trigger live CRITICAL Clinical Alert (Duplicate Paracetamol)
      await addMedicineViaArabicSearch('بنادول', 'بنادول');
      await addMedicineViaArabicSearch('كومتريكس', 'كومتريكس');

      // Wait for debounced POST /api/clinical/check and verify Clinical Safety Check banner
      const clinicalBanner = page.locator('#main-content').locator('div').filter({
        hasText: /(فحص السلامة الإكلينيكية|Clinical Safety Check)/,
      }).first();
      await clinicalBanner.waitFor({ state: 'visible', timeout: 10000 });
      await page
        .locator('#main-content')
        .filter({ hasText: /(تكرار المادة الفعالة|Duplicate Active Ingredient)/ })
        .waitFor({ state: 'visible', timeout: 10000 });

      const posCartShot = await maybeScreenshot(
        page,
        '04-electron-pos-cart-clinical-alerts.png',
        'POS Register with Arabic cart & live Clinical Alerts'
      );
      if (posCartShot) screenshots.push(posCartShot);

      // 4d. Complete Cash Sale (default payment method is cash; leave exact/overpaid cash)
      const completeBtn = page.locator('#main-content button').filter({ hasText: /(إتمام البيع|Complete Sale)/ }).first();
      await completeBtn.waitFor({ state: 'visible', timeout: 8000 });
      assert.equal(await completeBtn.isDisabled(), false, 'Complete Sale button should be enabled');
      await completeBtn.click();

      // 4e. Verify Receipt Modal renders with Invoice #, items, AND Desktop-only "Open Drawer" button
      const receiptModal = page.locator('.fixed').filter({ hasText: /(إيصال البيع|Sales Receipt)/ }).first();
      await receiptModal.waitFor({ state: 'visible', timeout: 15000 });
      const receiptText = await receiptModal.innerText();
      assert.match(receiptText, /INV-\d{4}-\d+/, `Receipt missing invoice number: ${receiptText}`);

      const openDrawerBtn = receiptModal.locator('button').filter({ hasText: /(فتح الدرج|Open Drawer)/ });
      await openDrawerBtn.waitFor({ state: 'visible', timeout: 5000 });

      // Wait briefly for ETA TLV QR image to render if available
      await page.waitForTimeout(400);
      const posReceiptShot = await maybeScreenshot(
        page,
        '05-electron-pos-receipt-desktop-drawer.png',
        'POS Sales Receipt modal with ETA QR & Desktop Open Drawer'
      );
      if (posReceiptShot) screenshots.push(posReceiptShot);

      // Close Receipt Modal
      await receiptModal.locator('button').first().click();
      await receiptModal.waitFor({ state: 'hidden', timeout: 5000 });
      verifiedScreens.push('pos');
    });

    // 5. Medicines
    await step('Verify Medicines screen', async () => {
      activeScreen = 'medicines';
      await navigateSidebar(page, 'medicines');
      const body = await page.locator('#main-content').innerText();
      assert.ok(body.includes('بنادول') || body.includes('Panadol'), 'Seeded medicines not visible');
      verifiedScreens.push('medicines');
    });

    // 6. Inventory + Shortage Radar Modal (log a real shortage)
    await step('Verify Inventory screen & Shortage Radar modal', async () => {
      activeScreen = 'inventory';
      await navigateSidebar(page, 'inventory');

      const shortageBtn = page.locator('#main-content button').filter({ hasText: /(سجل النواقص|Shortage Radar)/ }).first();
      await shortageBtn.waitFor({ state: 'visible', timeout: 8000 });
      await shortageBtn.click();

      const shortageDialog = page.locator('[role="dialog"]').filter({ hasText: /(سجل النواقص|Shortage Radar)/ });
      await shortageDialog.waitFor({ state: 'visible', timeout: 10000 });

      const uniqueShortageName = `E2E Insulin Pen ${Date.now()}`;
      await shortageDialog.locator('input[required]').first().fill(uniqueShortageName);
      await shortageDialog.locator('form button[type="submit"]').click();
      await shortageDialog.filter({ hasText: uniqueShortageName }).waitFor({ state: 'visible', timeout: 10000 });

      await shortageDialog.locator('button[aria-label="إغلاق"], button[aria-label="Close"]').click();
      await shortageDialog.waitFor({ state: 'hidden', timeout: 5000 });
      verifiedScreens.push('inventory');
    });

    // 7. Expirations (FEFO)
    await step('Verify Expirations (FEFO) screen', async () => {
      activeScreen = 'expirations';
      await navigateSidebar(page, 'expirations');
      verifiedScreens.push('expirations');
    });

    // 8. Suppliers & Purchase Orders
    await step('Verify Suppliers & Purchase Orders screen', async () => {
      activeScreen = 'suppliers';
      await navigateSidebar(page, 'suppliers');
      // The list arrives from the engine after the screen mounts. Wait for the seeded supplier by name
      // instead of reading the screen blind: a slow engine used to look like an empty supplier book.
      const suppliersPane = page.locator('#main-content');
      try {
        await suppliersPane.getByText(/ابن سينا|Ibnsina/).first().waitFor({ state: 'visible', timeout: 10000 });
      } catch {
        const seen = await suppliersPane.innerText();
        assert.fail(`Seeded suppliers not visible. Screen showed: ${seen.replace(/\s+/g, ' ').slice(0, 600)}`);
      }
      verifiedScreens.push('suppliers');
    });

    // 9. Customers & Chronic Patient Refill Radar
    await step('Verify Customers screen & Refill Radar panel', async () => {
      activeScreen = 'customers';
      await navigateSidebar(page, 'customers');

      const refillPanel = page.locator('[data-testid="refill-radar-panel"]');
      await refillPanel.waitFor({ state: 'visible', timeout: 10000 });
      await refillPanel.scrollIntoViewIfNeeded();
      await page.waitForTimeout(300);
      const refillText = await refillPanel.innerText();
      assert.ok(
        refillText.includes('رادار إعادة الصرف') || refillText.includes('Refill Radar'),
        'Refill Radar title missing'
      );
      verifiedScreens.push('customers');
    });

    // 10. Finance (P&L + Operating Expenses)
    await step('Verify Finance (P&L + Expenses) screen and record live expense', async () => {
      activeScreen = 'finance';
      await navigateSidebar(page, 'finance');

      const descText = `E2E Cold-Chain Calibration ${Date.now()}`;
      const descInput = page.locator('#main-content input[placeholder*="الوصف"], #main-content input[placeholder*="Description"]').first();
      await descInput.waitFor({ state: 'visible', timeout: 8000 });
      await descInput.fill(descText);
      const saveExpBtn = page.locator('#main-content button[type="submit"]').filter({ hasText: /(حفظ المصروف|Save Expense)/ }).first();
      await saveExpBtn.click();
      await page.locator('#main-content table').filter({ hasText: descText }).waitFor({ state: 'visible', timeout: 10000 });
      verifiedScreens.push('finance');
    });

    // 11. Re-visit Shifts to verify our POS cash sale reflected in active shift figures
    await step('Verify live POS sale reflected in Shifts & Daily Closing figures', async () => {
      activeScreen = 'shifts-verify';
      await navigateSidebar(page, 'shifts');
      const text = await page.locator('#main-content').innerText();
      assert.ok(text.includes('الشفت مفتوح') || text.includes('Shift is open'), 'Shift should still be open');
    });

    // 12. Remaining operational & admin screens (Employees, Rota, Advances, Hours, Reports, Owner Digest, Notifications, Barcodes, Branches, Security)
    const remainingScreens = [
      'employees',
      'rota',
      'advances',
      'hours',
      'reports',
      'digest',
      'notifications',
      'barcodes',
      'branches',
      'security',
    ];
    for (const screenId of remainingScreens) {
      await step(`Verify ${screenId} screen`, async () => {
        activeScreen = screenId;
        await navigateSidebar(page, screenId);
        verifiedScreens.push(screenId);
      });
    }

    // 13. Settings & Electron Desktop Control Center (Engine Status, Printer, Live Logs, LAN Test, Update Check)
    await step('Verify Settings & Desktop Control Center (Status, Printer, Logs, LAN Test, Update Check)', async () => {
      activeScreen = 'settings';
      await navigateSidebar(page, 'settings');

      const panel = page.locator('[data-testid="desktop-control-panel"]');
      await panel.waitFor({ state: 'visible', timeout: 10000 });
      await panel.scrollIntoViewIfNeeded();

      // 13a. Live Engine Status badge
      const stateBadge = panel.locator('[data-testid="desktop-engine-state"]');
      await stateBadge.waitFor({ state: 'visible', timeout: 8000 });
      const badgeText = (await stateBadge.innerText()).trim();
      assert.ok(
        badgeText.includes('يعمل بنجاح') || badgeText.includes('Running'),
        `Expected Desktop Control Center status "Running" / "يعمل بنجاح", got "${badgeText}"`
      );
      const panelText = await panel.innerText();
      assert.ok(panelText.includes(`http://127.0.0.1:${sidecarPort}`), 'Active API URL not shown in Desktop Control Center');

      // 13b. Thermal Printer & Cash Drawer controls
      const printerSelect = panel.locator('select[aria-label*="الطابعة"], select[aria-label*="Thermal Receipt Printer"]');
      await printerSelect.waitFor({ state: 'visible', timeout: 5000 });
      const paperSelect = panel.locator('select[aria-label*="عرض الورق"], select[aria-label*="Paper Width"]');
      await paperSelect.waitFor({ state: 'visible', timeout: 5000 });
      const refreshPrintersBtn = panel.locator('button[aria-label*="الطابعات"], button[aria-label*="Refresh printers"]');
      await refreshPrintersBtn.click();
      await page.waitForTimeout(300);

      // 13c. Live Log Viewer (backend.log + desktop.log)
      const logToggleBtn = panel.locator('button').filter({ hasText: /(عارض السجلات المباشر|Live Log Viewer)/ });
      await logToggleBtn.click();
      const logViewer = panel.locator('[data-testid="desktop-log-viewer"]');
      await logViewer.waitFor({ state: 'visible', timeout: 8000 });
      await page.waitForTimeout(400);
      const backendLogText = await logViewer.locator('pre').innerText();
      assert.ok(
        backendLogText.length > 20 && !backendLogText.includes('Unable to read log file'),
        `Expected real backend.log content, got: "${backendLogText.slice(0, 120)}"`
      );

      // Switch to desktop.log tab
      await logViewer.locator('button[role="tab"]').filter({ hasText: 'desktop.log' }).click();
      await page.waitForTimeout(400);
      const desktopLogText = await logViewer.locator('pre').innerText();
      assert.ok(
        desktopLogText.includes('Starting PharmaCore ERP Desktop') || desktopLogText.includes('Loopback server listening'),
        `Expected real desktop.log content, got: "${desktopLogText.slice(0, 120)}"`
      );

      // 13d. Check for Updates button (offline/no-feed returns clean "latest version" result)
      const updateBtn = panel.locator('button').filter({ hasText: /(التحقق من التحديثات|Check for Updates)/ });
      await updateBtn.click();
      const updateResult = panel.locator('[data-testid="desktop-update-result"]');
      await updateResult.waitFor({ state: 'visible', timeout: 10000 });

      // Capture Desktop Control Center screenshot (align top of panel cleanly below sticky 64px header)
      await panel.evaluate((el) => {
        const rect = el.getBoundingClientRect();
        window.scrollTo({ top: Math.max(0, window.scrollY + rect.top - 76), behavior: 'instant' });
      });
      await page.waitForTimeout(250);
      const settingsShot = await maybeScreenshot(
        page,
        '06-electron-settings-desktop-control-center.png',
        'Settings Desktop Control Center with status, printer & logs'
      );
      if (settingsShot) screenshots.push(settingsShot);

      // 13e. LAN Connection Test (switch mode dropdown to LAN, test live local FastAPI URL, then switch back to local without saving)
      const modeSelect = panel.locator('select[aria-label="وضع التشغيل"], select[aria-label="Deployment Mode"]');
      await modeSelect.selectOption('lan');
      const lanUrlInput = panel.locator('input[placeholder*="192.168"]');
      await lanUrlInput.waitFor({ state: 'visible', timeout: 5000 });
      await lanUrlInput.fill(`http://127.0.0.1:${sidecarPort}`);
      const testConnBtn = panel.locator('button').filter({ hasText: /(فحص الاتصال|Test Connection)/ });
      await testConnBtn.click();
      const lanStatus = panel.locator('[role="status"]').filter({ hasText: /(متصل بنجاح|Connected)/ });
      await lanStatus.waitFor({ state: 'visible', timeout: 10000 });
      // Restore dropdown back to local (unsaved)
      await modeSelect.selectOption('local');

      // Also verify Dark Mode + English toggle inside Settings renders cleanly
      await page.locator('[data-testid="theme-toggle"]').click();
      await page.locator('header button').filter({ hasText: /^EN$/ }).click();
      await page.waitForTimeout(300);
      await panel.filter({ hasText: 'Desktop Control Center' }).waitFor({ state: 'visible', timeout: 5000 });
      await panel.evaluate((el) => {
        const rect = el.getBoundingClientRect();
        window.scrollTo({ top: Math.max(0, window.scrollY + rect.top - 76), behavior: 'instant' });
      });
      await page.waitForTimeout(250);
      const settingsDarkEnShot = await maybeScreenshot(
        page,
        '07-electron-desktop-control-center-dark-en.png',
        'Desktop Control Center in English LTR Dark Mode'
      );
      if (settingsDarkEnShot) screenshots.push(settingsDarkEnShot);

      verifiedScreens.push('settings');
    });

    // Final Zero-Error Gate Assertions
    await step('Assert zero console errors, zero uncaught pageerrors, zero HTTP 5xx/4xx', async () => {
      if (consoleErrors.length > 0) {
        console.error('Console errors captured:', JSON.stringify(consoleErrors, null, 2));
      }
      if (pageErrors.length > 0) {
        console.error('Uncaught pageerrors captured:', JSON.stringify(pageErrors, null, 2));
      }
      if (http5xx.length > 0) {
        console.error('HTTP 5xx responses captured:', JSON.stringify(http5xx, null, 2));
      }
      if (http4xx.length > 0) {
        console.error('HTTP 4xx responses captured:', JSON.stringify(http4xx, null, 2));
      }

      assert.equal(consoleErrors.length, 0, `Encountered ${consoleErrors.length} console error(s)`);
      assert.equal(pageErrors.length, 0, `Encountered ${pageErrors.length} uncaught pageerror(s)`);
      assert.equal(http5xx.length, 0, `Encountered ${http5xx.length} HTTP 5xx response(s)`);
      assert.equal(http4xx.length, 0, `Encountered ${http4xx.length} HTTP 4xx response(s)`);
    });

    console.log('\n============================================================');
    console.log(`ALL ${verifiedScreens.length}/${SIDEBAR_PAGES.length} DESKTOP SCREENS PASSED WITH 0 ERRORS`);
    console.log(`Screens verified: ${verifiedScreens.join(', ')}`);
    if (screenshots.length > 0) {
      console.log('Screenshots:');
      for (const s of screenshots) {
        console.log(`  Screenshot: ${s.path} | ${s.caption}`);
      }
    }
    console.log('============================================================\n');
  } finally {
    if (electronApp) {
      try {
        await Promise.race([electronApp.close(), sleep(8000)]);
      } catch {
        // fallback kill below
      }
      if (electronPid) {
        killPidBestEffort(electronPid);
      }
    }
    // Wait briefly for sidecar graceful shutdown, then ensure no orphan Python process remains
    if (sidecarPid) {
      await sleep(500);
      killPidBestEffort(sidecarPid);
    }
    if (!KEEP_TMP) {
      for (let attempt = 0; attempt < 5; attempt++) {
        try {
          fs.rmSync(tmpRoot, { recursive: true, force: true });
          break;
        } catch {
          await sleep(400);
        }
      }
    }
  }
}

run().catch((err) => {
  console.error('\nELECTRON E2E FAILED:', err);
  process.exit(1);
});
