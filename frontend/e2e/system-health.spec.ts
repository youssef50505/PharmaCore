import { expect, test } from './fixtures';
import { readFileSync } from 'node:fs';

// Owner sees the System Health panel on the Security page; a backup moves the "last backup" card to green.
test('system health panel (Arabic)', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('navigation').getByText('الأمان والنسخ الاحتياطي', { exact: true }).click();
  const panel = page.getByTestId('system-health');
  await expect(panel.getByText('صحة النظام')).toBeVisible({ timeout: 15_000 });
  await expect(panel.getByTestId('health-db')).toContainText(/[\d.]+ م\.ب/);
  // first-day checklist: demo owner still has the default password, default password
  const first = page.getByTestId('first-day');
  await expect(first).toContainText('تجهيز أول يوم شغل');
  await expect(page.getByTestId('first-day-owner_password')).toHaveAttribute('data-done', '0');
  await expect(page.getByTestId('first-day-restore_tested')).toHaveAttribute('data-done', '0');
  // no timer before the screenshot: the checklist attributes were asserted just above
  await first.scrollIntoViewIfNeeded();
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/first-day-before-ar.png` : undefined });
  await page.getByRole('button', { name: 'إنشاء نسخة احتياطية الآن' }).click();
  await expect(page.getByTestId('first-day-backup_made')).toHaveAttribute('data-done', '1', { timeout: 15_000 });
  await expect(page.getByTestId('first-day-restore_tested')).toHaveAttribute('data-done', '0');
  // the step says "press «فحص» on a backup": the check must exist and must be what completes it
  await page.getByRole('button', { name: 'فحص', exact: true }).first().click();
  await expect(page.getByTestId('first-day-restore_tested')).toHaveAttribute('data-done', '1', { timeout: 15_000 });
  await expect(panel.getByTestId('health-backup')).toContainText('أقل من ساعة', { timeout: 15_000 });
  await expect(panel.getByTestId('health-errors')).toContainText('لا توجد أخطاء');
  // diagnostics bundle downloads as one JSON file with no secrets
  const [dl] = await Promise.all([page.waitForEvent('download'), panel.getByTestId('diagnostics-download').click()]);
  expect(dl.suggestedFilename()).toMatch(/^pharmacore-diagnostics-.*\.json$/);
  const bundle = JSON.parse(readFileSync((await dl.path()) as string, 'utf8'));
  expect(bundle.bundle).toBe('pharmacore-diagnostics');
  expect(JSON.stringify(bundle)).not.toContain('admin123');
  // no timer before the screenshots: the diagnostics bundle was parsed just above
  await first.scrollIntoViewIfNeeded();
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/first-day-after-backup-ar.png` : undefined });
  await panel.scrollIntoViewIfNeeded();
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/system-health-ar.png` : undefined });
});
