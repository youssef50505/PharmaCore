import { expect, test } from '@playwright/test';

const shot = (name: string) => (process.env.SHOT_DIR ? { path: `${process.env.SHOT_DIR}/${name}.png` } : {});

test.describe('login screen UX (Arabic, RTL)', () => {
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  });

  test('phone: the form is the first thing on screen, wrong password shows a plain Arabic error', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    const user = page.getByLabel('اسم المستخدم');
    const submit = page.getByRole('button', { name: 'دخول' });
    await expect(user).toBeFocused();
    // above the fold: the sign-in button is inside the first screen
    const box = await submit.boundingBox();
    expect(box!.y + box!.height).toBeLessThan(844);
    await expect(page.getByRole('button', { name: 'English (LTR)' }).first()).toBeVisible(); // language switch reachable without scrolling
    await page.screenshot(shot('login-mobile-ar'));

    await page.getByLabel('كلمة المرور', { exact: true }).fill('wrong-password');
    await submit.click();
    await expect(page.getByRole('alert')).toHaveText('اسم المستخدم أو كلمة المرور غلط.');
    await page.screenshot(shot('login-mobile-error-ar'));
  });

  test('keyboard only: type, Tab to the eye button, Enter signs in', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByLabel('اسم المستخدم')).toBeFocused();
    await page.keyboard.press('Control+A');
    await page.keyboard.type('admin');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Control+A');
    await page.keyboard.type('admin123');
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'إظهار كلمة المرور' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByLabel('كلمة المرور', { exact: true })).toHaveAttribute('type', 'text');
    await page.screenshot(shot('login-desktop-ar'));
    await page.getByLabel('كلمة المرور', { exact: true }).press('Enter');
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  });
});
