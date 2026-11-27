// AR screenshot: first-run setup wizard on an empty production DB.
import { chromium } from '@playwright/test';
const out = process.argv[2] || '/downloads/shot5.png';
const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
const page = await ctx.newPage();
await page.goto('http://localhost:5173/', { waitUntil: 'networkidle' });
await page.getByText('إعداد الصيدلية لأول مرة').waitFor({ timeout: 20000 });
await page.waitForTimeout(600);
await page.screenshot({ path: out });
// fill step 1 and go to step 2 for a second shot
await page.getByPlaceholder('اسم الصيدلية بالعربي').fill('صيدلية النور');
await page.getByPlaceholder('اسم الصيدلية بالإنجليزي').fill('El Noor Pharmacy');
await page.getByText('التالي').click();
await page.waitForTimeout(400);
await page.screenshot({ path: out.replace('.png', '-step2.png') });
await browser.close();
console.log('saved', out);
