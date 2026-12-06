import { expect, test } from '@playwright/test';
import { readFileSync } from 'fs';

// Owner exports all data from the Security page and gets a zip with the manifest.
test('owner data export (Arabic)', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('navigation').getByText('الأمان والنسخ الاحتياطي', { exact: true }).click();
  const btn = page.getByTestId('export-all');
  await expect(btn).toContainText('تصدير كل البيانات');
  const [download] = await Promise.all([page.waitForEvent('download'), btn.click()]);
  expect(download.suggestedFilename()).toMatch(/^pharmacore_export_\d{8}_\d{6}\.zip$/);
  const path = await download.path();
  const head = readFileSync(path!).subarray(0, 2).toString();
  expect(head).toBe('PK');
  await expect(page.getByText('تم تحميل ملف التصدير')).toBeVisible();
  // no timer before the screenshot: the download and the confirmation text were already asserted
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/data-export-ar.png` : undefined });
});
