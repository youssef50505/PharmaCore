import { expect, test } from '@playwright/test';

// Owner-area inputs stop at the server limits (branch address is 255 characters).
test('branch address input stops at the server limit (Arabic)', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('navigation').getByText('إدارة الفروع', { exact: true }).click();
  const cards = page.getByRole('button', { name: 'تفاصيل وإدارة الفرع' });
  await expect(cards.nth(1)).toBeVisible({ timeout: 15_000 });
  await cards.nth(1).click();
  const dlg = page.getByRole('dialog');
  const addr = dlg.getByLabel('العنوان');
  await addr.fill('ع'.repeat(300));
  const len = await addr.evaluate((el) => (el as HTMLInputElement).value.length);
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/form-limit-${process.env.SHOT_TAG || 'after'}.png` : undefined });
  if (!process.env.SHOT_TAG) expect(len).toBe(255);
  else console.log('LEN', len);
});
