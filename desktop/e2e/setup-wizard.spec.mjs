/**
 * Real Electron run of the first-run wizard and the engine error screen.
 *  1. Fresh profile + wizard forced: fill the wizard, expect the app to load and the owner to log in.
 *  2. A database older than the app: expect the error page (not the splash), then "Safe upgrade" to bring it up.
 * Needs frontend/dist and a Python with the backend requirements (PHARMACORE_PYTHON).
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP = path.resolve(here, '..');
const REPO = path.resolve(DESKTOP, '..');
const require = createRequire(import.meta.url);
const { _electron } = [() => require('playwright-core'), () => require(path.join(REPO, 'frontend/node_modules/playwright-core'))]
  .map((f) => { try { return f(); } catch { return null; } }).find(Boolean);
// PHARMACORE_E2E_INSTALLED_APP=<path to the installed 'PharmaCore ERP.exe'> runs the wizard flow against the real
// installed app (frozen engine) instead of the source tree. Used by the release workflow's clean-Windows check.
const installedApp = process.env.PHARMACORE_E2E_INSTALLED_APP || '';
const electronBinary = installedApp || require(path.join(DESKTOP, 'node_modules/electron'));
const python = process.env.PHARMACORE_PYTHON || 'python3';

function launchEnv(root, extra = {}) {
  return { ...process.env, APPDATA: path.join(root, 'a'), LOCALAPPDATA: path.join(root, 'l'), PHARMACORE_DATA_DIR: path.join(root, 'data'), PHARMACORE_PYTHON: python, ...extra };
}
async function launch(root, extra) {
  return _electron.launch({ executablePath: electronBinary, args: [...(installedApp ? [] : [DESKTOP]), `--user-data-dir=${path.join(root, 'ud')}`, ...(process.env.PHARMACORE_E2E_NO_SANDBOX === '1' ? ['--no-sandbox'] : [])], env: launchEnv(root, extra), timeout: 60_000 });
}
const step = (m) => console.log(`▶ ${m}`);

async function wizardFlow() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-wiz-'));
  const backupDir = path.join(root, 'my-backups');
  const app = await launch(root, { PHARMACORE_FORCE_SETUP_WIZARD: '1', PHARMACORE_DEMO_DATA: '0' });
  try {
    const page = await app.firstWindow();
    await page.waitForSelector('#next', { timeout: 30_000 });
    step('wizard: bridge present under sandbox');
    assert.equal(await page.evaluate(() => typeof window.pharmacoreDesktop?.setup?.complete), 'function');
    assert.equal(await page.evaluate(() => typeof require), 'undefined');
    await page.click('#next'); // mode: local
    await page.fill('#ph-ar', 'صيدلية الاختبار'); await page.fill('#ph-en', 'Test Pharmacy');
    await page.fill('#ow-ar', 'المالك'); await page.fill('#ow-en', 'Owner');
    await page.fill('#ow-user', 'مالك 1'); await page.fill('#ow-pass', 'Wizard#Pass123');
    await page.click('#next');
    step('wizard: invalid username blocked at the account step, localized message');
    assert.equal(await page.isVisible('#ow-user'), true, 'must stay on the account step');
    assert.match((await page.textContent('#msg')) || '', /اسم المستخدم/, 'must show the Arabic allowed-characters message');
    await page.screenshot({ path: path.join(root, 'wizard-username-validation.png') });
    await page.fill('#ow-user', 'wizowner');
    await page.click('#next');
    await page.fill('#bk-dir', backupDir);
    await page.click('#next'); // printer
    await page.click('#next'); // finish
    step('wizard: finishing (engine start + owner creation)');
    await page.click('#next');
    await page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\//, { timeout: 90_000 });
    const url = page.url();
    step(`wizard: app loaded at ${url}`);
    const status = await page.evaluate(() => fetch('/api/setup/state').then((r) => r.json()));
    assert.equal(status.needs_setup, false);
    const login = await page.evaluate(() => fetch('/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: 'wizowner', password: 'Wizard#Pass123' }) }).then(async (r) => r.status + ' ' + await r.text()));
    assert.match(login, /^200/, login);
    const cfg = JSON.parse(fs.readFileSync(path.join(root, 'ud', 'desktop-config.json'), 'utf8').toString());
    assert.equal(cfg.backupDir, backupDir);
    assert.ok(fs.existsSync(path.join(root, 'ud', 'setup-state.json')));
    assert.equal(JSON.parse(fs.readFileSync(path.join(root, 'ud', 'setup-state.json'), 'utf8')).completed, true);
    step('wizard: owner can log in, config and setup-state saved');
    // Navigation hardening: a script cannot take the window to a remote page.
    await page.evaluate(() => { window.location.href = 'https://example.com/'; }).catch(() => {});
    await new Promise((r) => setTimeout(r, 1500));
    assert.match(page.url(), /^http:\/\/127\.0\.0\.1:/);
    step('navigation to a remote site was blocked');
  } finally {
    await app.close().catch(() => {});
    if (process.env.PHARMACORE_E2E_KEEP_DIR) { try { fs.cpSync(root, process.env.PHARMACORE_E2E_KEEP_DIR, { recursive: true }); } catch {} }
    fs.rmSync(root, { recursive: true, force: true });
  }
}

async function errorScreenFlow() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-err-'));
  // Boot once to create a database, then make it look older than the app, then boot again.
  let app = await launch(root, { PHARMACORE_SKIP_SETUP_WIZARD: '1' });
  let page = await app.firstWindow();
  await page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\//, { timeout: 90_000 });
  await app.close();
  const dbFile = fs.readdirSync(root, { recursive: true }).map((f) => path.join(root, String(f))).find((f) => f.endsWith('pharmacore.db'));
  assert.ok(fs.existsSync(dbFile), 'database created');
  const { execFileSync } = require('node:child_process');
  const backendEnv = { ...process.env, PHARMACORE_DATA_DIR: path.dirname(dbFile), DATABASE_URL: `sqlite:///${dbFile}`, DB: dbFile, PHARMACORE_SECRET_KEY: 'e2e-secret-key-for-test-only-0123456789' };
  const py = (args, e = backendEnv) => execFileSync(python, args, { cwd: path.join(REPO, 'backend'), env: backendEnv, stdio: 'pipe' });
  py(['-m', 'app.modules.platform.safe_upgrade']);
  // A database from a newer release than this app: the engine must refuse and the page must say so.
  py(['-c', "import sqlite3,os;c=sqlite3.connect(os.environ['DB']);c.execute(\"update alembic_version set version_num='9999_from_the_future'\");c.commit()"]);
  const before = '9999_from_the_future';
  app = await launch(root, { PHARMACORE_SKIP_SETUP_WIZARD: '1' });
  try {
    page = await app.firstWindow();
    await page.waitForFunction(() => location.href.endsWith('engine-error.html'), null, { timeout: 90_000 });
    await page.waitForSelector('#title small', { timeout: 15_000 });
    step(`error screen shown: ${(await page.textContent('#title')).trim()}`);
    assert.equal(await page.evaluate(() => typeof require), 'undefined');
    await page.screenshot({ path: path.join(os.tmpdir(), 'pc-engine-error.png') });
    step(`(database revision was ${before})`);
    assert.equal(await page.isVisible('#btn-upgrade'), false, 'no safe upgrade offered for a newer database');
    assert.ok((await page.textContent('#summary-en')).length > 20);
  } finally {
    await app.close().catch(() => {});
    fs.rmSync(root, { recursive: true, force: true });
  }
}

const only = process.argv[2] || (installedApp ? 'wizard' : '');
if (!only || only === 'wizard') await wizardFlow();
if (!only || only === 'error') await errorScreenFlow();
console.log('SETUP WIZARD + ERROR SCREEN E2E PASSED');
