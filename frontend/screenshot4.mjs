// AR screenshot: shared-device lock screen with "إنهاء شغلي" (End my work).
import { chromium } from '@playwright/test';

const out = process.argv[2] || '/downloads/shot4.png';
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
const page = await ctx.newPage();
// enable shared device mode
const r0 = await page.request.post('http://localhost:5173/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
const t0 = (await r0.json()).access_token;
await page.request.put('http://localhost:5173/api/settings', { headers: { Authorization: `Bearer ${t0}` }, data: { settings: { shared_device_mode: 'true' } } });
// UI login opens a work session
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' });
await page.locator('input[type="text"]').first().fill('admin');
await page.locator('input[type="password"]').first().fill('admin123');
await page.locator('button[type="submit"]').first().click();
await page.waitForFunction(() => !!localStorage.getItem('pharmacore_token'), null, { timeout: 15000 });
await page.waitForTimeout(1500);
try { await page.keyboard.press('Escape'); } catch {}
// lock the session server-side, then reload so the app hits 401 session_locked
const tok = await page.evaluate(() => localStorage.getItem('pharmacore_token'));
console.log('tok?', !!tok);
const rl = await page.request.post('http://localhost:5173/api/sessions/lock', { headers: { Authorization: `Bearer ${tok}` }, data: {} });
console.log('lock', rl.status(), await rl.text());
// the app's next heartbeat gets 401 session_locked and the lock screen takes over
await page.mouse.move(700, 500);
await page.getByText('إنهاء شغلي', { exact: false }).first().waitFor({ timeout: 60000 });
await page.waitForTimeout(400);
await page.screenshot({ path: out, fullPage: false });
await browser.close();
console.log('saved', out);
