import { test, expect } from '@playwright/test';

// Arabic UI: the shift closing slip prints centred on the page and keeps RTL direction.
test('closing slip prints centred and right-to-left (Arabic)', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  page.on('dialog', (d) => d.accept());
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('navigation').getByText('الشفت والدرج').click();

  const openBtn = page.getByRole('button', { name: 'فتح الشفت' });
  const closeBtn = page.getByRole('button', { name: 'قفل الشفت' });
  await expect(openBtn.or(closeBtn).first()).toBeVisible({ timeout: 15_000 });
  if (await openBtn.isVisible().catch(() => false)) {
    await page.locator('label', { hasText: 'الكاش في الدرج عند الفتح' }).locator('input').fill('100');
    await openBtn.click();
    await expect(page.getByText('الشفت مفتوح')).toBeVisible({ timeout: 15_000 });
  }
  // An amount no drawer can expect, so the Arabic reason field is always required and always printed.
  await page.locator('label', { hasText: 'الكاش المعدود' }).locator('input').fill('987654');
  const reason = page.locator('label', { hasText: 'سبب العجز أو الزيادة' }).locator('input');
  await expect(reason).toBeVisible({ timeout: 5_000 });
  await reason.fill('اختبار');
  await closeBtn.click();
  await expect(page.getByTestId('closing-slip')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId('closing-slip')).toContainText('اختبار');

  await page.emulateMedia({ media: 'print' });
  const area = page.locator('.print-area');
  await expect(area).toHaveAttribute('dir', 'rtl');
  // auto margins resolve to equal, non-zero left and right margins when the slip is centred
  const { ml, mr } = await area.evaluate((el) => {
    const cs = getComputedStyle(el);
    return { ml: parseFloat(cs.marginLeft), mr: parseFloat(cs.marginRight) };
  });
  expect(ml).toBeGreaterThan(10);
  expect(Math.abs(ml - mr)).toBeLessThan(2);
});
