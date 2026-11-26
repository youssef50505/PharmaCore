// AR screenshot: Hours page with shared-device mode ON and a live session (who-is-on + daily hours).
import { chromium } from '@playwright/test';

const out = process.argv[2] || '/downloads/shot3.png';
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1100 }, deviceScaleFactor: 2 });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
const page = await ctx.newPage();
// enable shared device mode first (API login just for the settings call)
const r0 = await page.request.post('http://localhost:5173/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
const t0 = (await r0.json()).access_token;
const rs = await page.request.put('http://localhost:5173/api/settings', {
  headers: { Authorization: `Bearer ${t0}` },
  data: { settings: { shared_device_mode: 'true' } },
});
console.log('settings PUT', rs.status());
// now the real UI login opens a work session
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' });
await page.locator('input[type="text"]').first().fill('admin');
await page.locator('input[type="password"]').first().fill('admin123');
await page.locator('button[type="submit"]').first().click();
await page.waitForLoadState('networkidle');

// open Hours page
await page.getByText('ساعات عملي', { exact: false }).first().click();
await page.getByText('ساعات كل موظف', { exact: false }).first().waitFor({ timeout: 15000 });
// dismiss the set-PIN prompt if it appears
try { await page.keyboard.press('Escape'); await page.waitForTimeout(300); } catch {}
try { const x = page.locator('button', { hasText: '✕' }).first(); if (await x.isVisible({ timeout: 1500 })) await x.click(); } catch {}
await page.getByText('ساعات كل موظف', { exact: false }).first().scrollIntoViewIfNeeded();
await page.waitForTimeout(500);
await page.screenshot({ path: out, fullPage: false });
await browser.close();
console.log('saved', out);
