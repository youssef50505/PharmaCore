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

test('delivery my-hours dashboard', async ({ page }) => {
  await login(page, 'delivery', 'deliver123');
  await toArabic(page);
  await page.waitForTimeout(2500);
  await page.screenshot({ path: `${OUT}/pharma-4-dashboard-delivery-ar-light.png`, fullPage: true });
});

test('permissions modal', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  await toArabic(page);
  await navItem(page, 'الموظفون والورديات').click();
  const permBtn = page.locator('button[title="صلاحيات مخصصة"]').first();
  await expect(permBtn).toBeVisible({ timeout: 20_000 });
  await permBtn.click();
  const modal = page.locator('div.fixed').filter({ hasText: 'صلاحيات مخصصة' });
  await expect(modal).toBeVisible();
  // give this employee one extra allow and one deny so the tri-state shows in the shot
  await modal.getByRole('button', { name: 'سماح', exact: true }).first().click();
  await modal.getByRole('button', { name: 'منع', exact: true }).nth(1).click();
  await page.screenshot({ path: `${OUT}/pharma-5-permissions-modal-ar-light.png` });
  await modal.getByRole('button', { name: 'حفظ', exact: true }).click();
  await expect(page.getByText('تم تحديث الصلاحيات')).toBeVisible({ timeout: 15_000 });
});

test('employee sales report', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  await toArabic(page);
  const resp = page.waitForResponse((r) => r.url().includes('/api/reports/employee-sales') && r.ok(), { timeout: 30_000 });
  await navItem(page, 'التقارير والتحليلات').click();
  await resp;
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${OUT}/pharma-6-employee-sales-report-ar-light.png`, fullPage: true });
});
