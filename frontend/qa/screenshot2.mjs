// Logs in as admin, AR UI, Settings: enables shared device mode toggle, saves, captures success toast.
import { chromium } from '@playwright/test';

const out = process.argv[2] || './shot2.png';
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
const page = await ctx.newPage();
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' });
await page.locator('input[type="text"]').first().fill('admin');
await page.locator('input[type="password"]').first().fill(process.env.PHARMACORE_QA_PASSWORD || 'admin123');
await page.locator('button[type="submit"]').first().click();
await page.waitForLoadState('networkidle');
await page.getByText('الإعدادات', { exact: false }).first().click();
await page.getByText('الجهاز المشترك (الحضور من تسجيل الدخول)').first().waitFor({ timeout: 15000 });
await page.getByText('الجهاز المشترك (الحضور من تسجيل الدخول)').first().scrollIntoViewIfNeeded();
// toggle shared device mode on
await page.getByText('وضع الجهاز المشترك', { exact: true }).first().click();
// save
await page.getByText('حفظ إعدادات الجهاز المشترك').first().click();
await page.getByText('تم حفظ إعدادات الجهاز المشترك').first().waitFor({ timeout: 10000 });
await page.waitForTimeout(300);
await page.screenshot({ path: out, fullPage: false });
await browser.close();
console.log('saved', out);
