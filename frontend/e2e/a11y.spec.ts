import { test, expect } from '@playwright/test';

// Real-keyboard accessibility pass on the owner dialogs (Arabic, the default locale).

test('quick-switch dialog: focus trap, Escape closes, focus returns to opener', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.getByLabel('اسم المستخدم').fill('admin');
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin123');
  await page.getByRole('button', { name: 'دخول' }).click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });

  const opener = page.getByLabel('تبديل المستخدم');
  await opener.focus();
  await opener.click();
  const dlg = page.getByRole('dialog', { name: 'تبديل المستخدم' });
  await expect(dlg).toBeVisible();

  // focus starts inside the dialog and Tab keeps it there
  await expect(async () => {
    const inside = await page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null);
    expect(inside).toBe(true);
  }).toPass();
  for (let i = 0; i < 12; i++) await page.keyboard.press('Tab');
  for (let i = 0; i < 12; i++) await page.keyboard.press('Shift+Tab');
  const stillInside = await page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null);
  expect(stillInside).toBe(true);

  // the focused control shows a visible focus ring
  const ring = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement;
    const s = getComputedStyle(el);
    return { outline: s.outlineStyle, width: s.outlineWidth, shadow: s.boxShadow };
  });
  expect(ring.outline !== 'none' && ring.width !== '0px' || ring.shadow !== 'none').toBe(true);

  // Escape closes and focus goes back to the opener
  await page.keyboard.press('Escape');
  await expect(dlg).toBeHidden();
  const backOnOpener = await page.evaluate(() => document.activeElement?.getAttribute('aria-label'));
  expect(backOnOpener).toBe('تبديل المستخدم');
});
