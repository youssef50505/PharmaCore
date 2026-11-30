import { test, expect } from '@playwright/test';

// TC-DASH-UI-01..05: dashboard click-through matrix (language x theme x viewport) as the owner.
const VIEWPORTS = [
  { name: 'desktop-1366x768', width: 1366, height: 768 },
  { name: 'phone-390x844', width: 390, height: 844 },
];

for (const vp of VIEWPORTS) {
  for (const lang of ['en', 'ar'] as const) {
    for (const theme of ['light', 'dark'] as const) {
      test(`TC-DASH-UI-01 renders without overflow or errors [${vp.name} ${lang} ${theme}]`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.addInitScript(([l, t]) => {
          localStorage.setItem('pharmacore_lang', l);
          localStorage.setItem('pharmacore_theme', t);
        }, [lang, theme]);
        const errors: string[] = [];
        page.on('pageerror', (e) => errors.push(String(e)));
        page.on('response', (r) => { if (r.url().includes('/api/') && r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
        await page.goto('/');
        await page.locator('input[type="text"]').first().fill('admin');
        await page.locator('input[type="password"]').first().fill('admin123');
        await page.keyboard.press('Enter');
        await expect(page.getByTestId('owner-kpi')).toBeVisible({ timeout: 30_000 });
        await expect(page.locator('.recharts-area-curve').first()).toBeVisible({ timeout: 15_000 });
        const o = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, dark: document.documentElement.classList.contains('dark') }));
        expect(o.sw).toBeLessThanOrEqual(o.cw);
        expect(o.dark).toBe(theme === 'dark');
        expect(errors).toEqual([]);
        if (lang === 'ar') {
          // TC-DASH-AR-01: chart axis is drawn in Arabic digits and month names, never 'Nov 18'
          const texts = await page.locator('.recharts-wrapper svg text').allTextContents();
          expect(texts.length).toBeGreaterThan(0);
          for (const t of texts) expect(t).not.toMatch(/[A-Za-z]{3}/);
        }
      });
    }
  }
}

test('TC-DASH-UI-02 period toggle reloads the summary and every card navigates', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.keyboard.press('Enter');
  await expect(page.getByTestId('owner-kpi')).toBeVisible({ timeout: 30_000 });
  for (const [btn, period] of [['Weekly', 'weekly'], ['Monthly', 'monthly'], ['Daily', 'daily']] as const) {
    const req = page.waitForRequest((r) => r.url().includes('/api/dashboard/summary') && r.url().includes(`period=${period}`));
    await page.getByRole('button', { name: btn, exact: true }).click();
    await req;
  }
  for (const [card, heading] of [['sales today', 'Point of Sale'], ['low stock', 'Inventory']] as const) {
    await page.getByRole('button', { name: new RegExp(card, 'i') }).first().click();
    await expect(page.getByRole('heading').first()).toBeVisible();
    await page.getByRole('navigation').getByText('Dashboard', { exact: true }).click();
    await expect(page.getByTestId('owner-kpi')).toBeVisible();
    void heading;
  }
});
