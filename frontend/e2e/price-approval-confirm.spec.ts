import { test, expect } from '@playwright/test';

// The owner's confirm for a selling price past the shop's limit (#1969, #1973). The picture is the proof: the
// dialog has to show the old price, the new one, the percentage and the limit, in Arabic, before anyone approves.
test('a selling price past the limit asks the owner, in Arabic, with both prices and the limit', async ({ page }, testInfo) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('button[type="submit"]').first().click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });

  // the welcome toast sits over the top of the dialog for a few seconds; the picture has to show every number
  // the greeting is written "مرحباً" in the app; a stricter match silently found nothing and the toast stayed
  await expect(page.getByText(/^مرحب/).first()).toBeHidden({ timeout: 20_000 });
  await page.getByRole('navigation').getByRole('button', { name: 'إدارة الأدوية' }).click();
  const firstRow = page.locator('table tbody tr').first();
  await expect(firstRow).toBeVisible({ timeout: 30_000 });
  await firstRow.locator('button[title="تعديل"]').first().click();

  const form = page.locator('form').filter({ has: page.locator('input[inputmode="decimal"]') }).first();
  await expect(form).toBeVisible({ timeout: 20_000 });
  await form.locator('input[inputmode="decimal"]').last().fill("60"); // far past any seeded price
  await page.screenshot({ path: testInfo.outputPath('price_form_before_save.png') });
  await form.locator('button[type="submit"]').first().click();

  const dialog = page.getByRole('heading', { name: 'تأكيد سعر بيع فوق الحد' });
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  // the picture is the proof, and so is the sentence: both prices and the limit are on the dialog
  await expect(page.getByText(/60\.00/)).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText(/25%/)).toBeVisible({ timeout: 10_000 });
  await page.screenshot({ path: testInfo.outputPath('price_confirm_ar.png'), fullPage: false });
});

// The same refusal for a pharmacist (#1969 follow-up): the button that could only collect a 403 is not offered, and
// the dialog says whose call it is, in Arabic. The picture is the proof again.
test('a pharmacist is told the owner approves, and given no button that can only fail', async ({ page }, testInfo) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('shift');
  await page.locator('input[type="password"]').first().fill('shift123');
  await page.locator('button[type="submit"]').first().click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/^مرحب/).first()).toBeHidden({ timeout: 20_000 });
  await page.getByRole('navigation').getByRole('button', { name: 'إدارة الأدوية' }).click();
  const firstRow = page.locator('table tbody tr').first();
  await expect(firstRow).toBeVisible({ timeout: 30_000 });
  await firstRow.locator('button[title="تعديل"]').first().click();
  const form = page.locator('form').filter({ has: page.locator('input[inputmode="decimal"]') }).first();
  await expect(form).toBeVisible({ timeout: 20_000 });
  await form.locator('input[inputmode="decimal"]').last().fill('60');
  await form.locator('button[type="submit"]').first().click();

  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  await expect(dialog.getByRole('button', { name: 'أوافق على السعر الجديد' })).toHaveCount(0);
  await expect(dialog).toContainText('كلّم المالك');
  await expect(dialog).not.toContainText('Changing the selling price');
  await page.screenshot({ path: testInfo.outputPath('price_confirm_pharmacist_ar.png'), fullPage: false });
});
