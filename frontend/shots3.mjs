import { chromium } from '@playwright/test';
const b = await chromium.launch();
const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, locale: 'ar-EG' });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); localStorage.setItem('pharmacore_theme', 'light'); });
const page = await ctx.newPage();
await page.goto('http://localhost:5173/');
await page.getByLabel('اسم المستخدم').fill('admin');
await page.getByLabel('كلمة المرور', { exact: true }).fill('admin123');
await page.getByRole('button', { name: 'دخول' }).click();
await page.getByRole('navigation').waitFor({ timeout: 30000 });
await page.evaluate(() => { location.hash = '#/reports'; }); await page.reload(); await page.getByRole('navigation').waitFor(); await page.waitForTimeout(3000);
await page.screenshot({ path: '/downloads/p18-crew3/1-reports-top.png' });
await page.screenshot({ path: '/downloads/p18-crew3/2-reports-full.png', fullPage: true });
const dates = await page.locator('input[type=date]').count(); console.log('date inputs', dates);
if (dates >= 2) { await page.locator('input[type=date]').nth(0).fill('2090-05-05'); await page.locator('input[type=date]').nth(1).fill('2090-05-05'); await page.waitForTimeout(2500); await page.screenshot({ path: '/downloads/p18-crew3/3-reports-future-day-empty.png' }); }
await b.close();
