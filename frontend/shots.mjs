import { chromium } from '@playwright/test';
const which = (process.argv[2] || 'all').split(',');
const b = await chromium.launch();
const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, locale: 'ar-EG', deviceScaleFactor: 1 });
await ctx.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); localStorage.setItem('pharmacore_theme', 'light'); });
const page = await ctx.newPage();
await page.goto('http://localhost:5173/');
await page.getByLabel('اسم المستخدم').fill('admin');
await page.getByLabel('كلمة المرور', { exact: true }).fill('admin123');
await page.getByRole('button', { name: 'دخول' }).click();
await page.getByRole('navigation').waitFor({ timeout: 30000 });
const go = async (hash) => { await page.evaluate((h) => { location.hash = h; }, hash); await page.reload(); await page.getByRole('navigation').waitFor(); await page.waitForTimeout(1500); };
const snap = (n) => page.screenshot({ path: `/downloads/shots/${n}.png` });
const run = { 
  ledger: async () => { await go('#/ledger'); await snap('1-trial-balance'); await page.getByRole('tab', { name: 'الميزانية' }).click(); await page.waitForTimeout(1200); await snap('2-balance-sheet'); },
  payroll: async () => { await go('#/payroll'); await snap('3-payroll'); },
  controlled: async () => { await go('#/controlled'); await snap('4-controlled'); },
  transfers: async () => { await go('#/transfers'); await snap('7-transfers'); },
  stockledger: async () => { await go('#/stockledger'); await snap('8-stock-ledger'); },
  suppliers: async () => { await go('#/suppliers'); await snap('6-suppliers-raw'); },
  pos: async () => { await go('#/pos'); await snap('5-pos-raw'); },
};
for (const k of Object.keys(run)) if (which.includes('all') || which.includes(k)) { try { await run[k](); } catch (e) { console.log('FAIL', k, e.message.split('\n')[0]); } }
await b.close();
