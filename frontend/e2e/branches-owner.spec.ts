import { expect, test } from '@playwright/test';

// Owner opens a branch: sees sales and stock, edits the phone, stock-holding branch cannot be stopped.
test('owner branch panel (Arabic)', async ({ page, request }) => {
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
  await expect(dlg.getByText('مبيعات اليوم')).toBeVisible({ timeout: 15_000 });
  await expect(dlg.getByText('الأقل مخزوناً')).toBeVisible();
  // no timer before the screenshot: the panel's own texts were asserted just above
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/branch-owner-panel-ar.png` : undefined });

  await dlg.getByLabel('التليفون').fill('0100-555');
  await dlg.getByRole('button', { name: 'حفظ', exact: true }).click();
  await expect(page.getByText('تم حفظ بيانات الفرع')).toBeVisible();

  await dlg.getByRole('button', { name: 'إيقاف الفرع' }).click();
  await expect(page.getByText(/لا يمكن إيقاف فرع/)).toBeVisible();
});
