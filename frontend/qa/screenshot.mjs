// Usage: node screenshot.mjs <outPath> [waitText] [scrollText]
// Logs in as admin (demo data), switches UI to Arabic, opens Settings, screenshots.
import { chromium } from '@playwright/test';

const out = process.argv[2] || './shot.png';
const waitText = process.argv[3] || null;
const scrollText = process.argv[4] || null;

const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
await ctx.addInitScript(() => {
  localStorage.setItem('pharmacore_lang', 'ar');
});
const page = await ctx.newPage();
page.on('pageerror', (e) => console.error('PAGEERROR', e.message));
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' });

// login as admin
await page.locator('input[type="text"]').first().fill('admin');
await page.locator('input[type="password"]').first().fill(process.env.PHARMACORE_QA_PASSWORD || 'admin123');
await page.locator('button[type="submit"]').first().click();
await page.waitForLoadState('networkidle');

// go to Settings from the sidebar
await page.getByText('الإعدادات', { exact: false }).first().click();
await page.waitForLoadState('networkidle');
if (waitText) {
  await page.getByText(waitText, { exact: false }).first().waitFor({ timeout: 15000 });
}
if (scrollText) {
  await page.getByText(scrollText, { exact: false }).first().scrollIntoViewIfNeeded();
  await page.waitForTimeout(400);
} else {
  await page.waitForTimeout(600);
}
await page.screenshot({ path: out, fullPage: false });
await browser.close();
console.log('saved', out);
