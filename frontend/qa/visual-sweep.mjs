/**
 * PharmaCore visual QA sweep.
 *
 * Logs in as each seeded demo role, visits every page outside the
 * medicines/inventory/POS/customers areas, and captures EN + AR screenshots
 * while recording console errors, page errors and failed API calls.
 *
 * Prerequisites (must already be running):
 *   backend:  cd backend && PHARMACORE_DEMO_DATA=1 python3 -m uvicorn app.main:app --port 8000
 *   frontend: cd frontend && npm run dev
 *
 * Usage:
 *   node qa/visual-sweep.mjs [role] [comma,separated,pageIds]
 *   QA_OUT=/tmp/shots QA_VIEWPORT=375x812 node qa/visual-sweep.mjs admin
 *
 * Output: <QA_OUT>/<role>/<page>-<lang>.png plus a per-run JSON report of
 * console/page/API problems. Default QA_OUT is ./qa-shots (gitignored).
 */
import { chromium } from '@playwright/test';
import { createRequire } from 'module';
import fs from 'fs';

const require = createRequire(import.meta.url);
// QA_A11Y=1 runs an axe-core WCAG 2 A/AA scan on every page and records violations.
const AXE_PATH = process.env.QA_A11Y ? require.resolve('axe-core/axe.min.js') : null;

const BASE = process.env.QA_BASE_URL || 'http://localhost:5173';
const OUT = process.env.QA_OUT || './qa-shots';
const [VP_W, VP_H] = (process.env.QA_VIEWPORT || '1366x800').split('x').map(Number);
// Below the lg breakpoint the sidebar is an off-canvas drawer (translated out of
// the viewport but still "visible" to Playwright), so nav clicks must open it first.
const IS_MOBILE = VP_W < 1024;

async function openMobileDrawer(page) {
  if (!IS_MOBILE) return;
  const ham = page.getByRole('button').filter({ has: page.locator('svg.lucide-menu') });
  if (await ham.count()) await ham.first().click({ timeout: 3000 }).catch(() => {});
  await page.waitForTimeout(400);
}

// pageId -> English nav label (pages outside medicines/stock/POS/customers)
const PAGES = {
  dashboard: 'Dashboard',
  expirations: 'Expirations (FEFO)',
  suppliers: 'Suppliers & Purchasing',
  finance: 'Financial Management',
  employees: 'Employees & Shifts',
  reports: 'Reports & Analytics',
  notifications: 'Notifications & Alerts',
  barcodes: 'Barcode & QR Studio',
  branches: 'Branch Management',
  security: 'Security & Backup',
  shifts: 'Shift & Cash Drawer',
  hours: 'My Hours',
  settings: 'Settings',
};

const ROLES = {
  admin: { user: 'admin', pass: 'admin123', pages: ['dashboard','expirations','suppliers','finance','employees','reports','notifications','barcodes','branches','security','shifts','hours','settings'] },
  shift_manager: { user: 'shift', pass: 'shift123', pages: ['dashboard','expirations','suppliers','employees','reports','notifications','barcodes','shifts','hours'] },
  cashier: { user: 'cashier', pass: 'cash123', pages: ['shifts','hours','notifications'] },
  delivery: { user: 'delivery', pass: 'deliver123', pages: ['hours'] },
};

const onlyRole = process.argv[2];
const onlyPages = process.argv[3] ? process.argv[3].split(',') : null;

const report = {};
const browser = await chromium.launch();

for (const [role, cfg] of Object.entries(ROLES)) {
  if (onlyRole && role !== onlyRole) continue;
  const ctx = await browser.newContext({ viewport: { width: VP_W, height: VP_H }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  page.setDefaultTimeout(8000);
  const problems = [];
  page.on('console', (m) => { if (m.type() === 'error') problems.push({ kind: 'console.error', text: m.text().slice(0, 300) }); });
  page.on('pageerror', (e) => problems.push({ kind: 'pageerror', text: String(e).slice(0, 300) }));
  page.on('response', (r) => { if (r.url().includes('/api/') && r.status() >= 400) problems.push({ kind: 'api', text: `${r.status()} ${r.url()}` }); });

  await page.goto(BASE);
  await page.locator('input[type="text"]').first().fill(cfg.user);
  await page.locator('input[type="password"]').first().fill(cfg.pass);
  await page.getByRole('button', { name: 'Sign In' }).click();
  await page.getByRole('navigation').waitFor({ state: 'attached', timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(1000);

  fs.mkdirSync(`${OUT}/${role}`, { recursive: true });

  for (const pid of cfg.pages) {
    if (onlyPages && !onlyPages.includes(pid)) continue;
    const label = PAGES[pid];
    const before = problems.length;
    try {
      await openMobileDrawer(page);
      await page.getByRole('navigation').getByText(label, { exact: true }).click();
      await page.waitForTimeout(2500);
      if (AXE_PATH) {
        await page.addScriptTag({ path: AXE_PATH });
        const violations = await page.evaluate(async () => {
          const r = await window.axe.run({ runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] } });
          return r.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, target: String(v.nodes[0]?.target?.[0] || '').slice(0, 120) }));
        });
        for (const v of violations) problems.push({ kind: 'a11y', text: `${v.impact} ${v.id} x${v.nodes} (${v.target})` });
      }
      await page.screenshot({ path: `${OUT}/${role}/${pid}-en.png`, fullPage: true });
      await page.getByRole('button', { name: 'عربي', exact: true }).click();
      await page.waitForTimeout(900);
      await page.screenshot({ path: `${OUT}/${role}/${pid}-ar.png`, fullPage: true });
      await page.getByRole('button', { name: 'EN', exact: true }).click();
      await page.waitForTimeout(600);
    } catch (e) {
      problems.push({ kind: 'qa-script', text: `${pid}: ${String(e).slice(0, 800)}` });
      try { await page.getByRole('button', { name: 'EN', exact: true }).click({ timeout: 2000 }); } catch {}
    }
    if (problems.length > before) {
      report[`${role}/${pid}`] = problems.slice(before);
    }
  }
  await ctx.close();
}

await browser.close();
const name = `report-${onlyRole || 'all'}${onlyPages ? '-' + onlyPages.length : ''}.json`;
fs.writeFileSync(`${OUT}/${name}`, JSON.stringify(report, null, 2));
console.log('DONE');
console.log(JSON.stringify(report, null, 2));
