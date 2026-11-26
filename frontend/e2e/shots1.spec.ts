import { test, expect, Page } from '@playwright/test';
import { login, navItem } from './helpers';

const OUT = '/downloads';
test.use({ viewport: { width: 1440, height: 900 } });

async function toArabic(page: Page) {
  const btn = page.getByRole('button', { name: 'عربي', exact: true });
  await expect(btn).toBeVisible({ timeout: 20_000 });
  await btn.click();
  await expect(page.getByRole('button', { name: 'EN', exact: true })).toBeVisible();
}

test('owner dashboard', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  await toArabic(page);
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${OUT}/pharma-1-dashboard-owner-ar-light.png`, fullPage: true });
});

test('shift manager dashboard', async ({ page }) => {
  await login(page, 'shift', 'shift123');
  await toArabic(page);
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${OUT}/pharma-2-dashboard-shift-manager-ar-light.png`, fullPage: true });
});

test('cashier dashboard', async ({ page }) => {
  await login(page, 'cashier', 'cash123');
  await toArabic(page);
  await navItem(page, 'لوحة التحكم').click();
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${OUT}/pharma-3-dashboard-cashier-ar-light.png`, fullPage: true });
});
