// AR screenshot: Settings page, demo-data restore section (demo mode on).
import { chromium } from '@playwright/test';
const out = process.argv[2] || '/downloads/shot6.png';
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
const page = await ctx.newPage();
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' });
await page.locator('input[type="text"]').first().fill('admin');
await page.locator('input[type="password"]').first().fill('admin123');
await page.locator('button[type="submit"]').first().click();
await page.waitForFunction(() => !!localStorage.getItem('pharmacore_token'), null, { timeout: 15000 });
await page.waitForTimeout(1500);
await page.goto('http://localhost:5173/#settings', { waitUntil: 'networkidle' }).catch(() => {});
// navigate via UI if hash routing absent: click settings nav
const nav = page.getByText('الإعدادات').first();
if (await nav.count()) await nav.click().catch(() => {});
await page.getByText('بيانات العرض التجريبي').waitFor({ timeout: 15000 });
await page.getByText('بيانات العرض التجريبي').scrollIntoViewIfNeeded();
await page.waitForTimeout(400);
await page.screenshot({ path: out });
await browser.close();
console.log('saved', out);
