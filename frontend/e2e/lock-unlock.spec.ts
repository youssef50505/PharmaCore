import { expect, test } from '@playwright/test';

// Shared computer: the screen locks when idle, the same person unlocks with the password, work continues.
test('idle lock then unlock (Arabic)', async ({ page, request }) => {
  const admin = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const auth = { Authorization: `Bearer ${admin.access_token}` };
  const put = (settings: Record<string, string>) => request.put('/api/settings', { headers: auth, data: { settings } });
  await put({ shared_device_mode: 'true', session_idle_lock_minutes: '1', session_pin_required: 'false' });
  try {
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
    await page.clock.install();
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('admin');
    await page.locator('input[type="password"]').first().fill('admin123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    await page.evaluate(() => localStorage.setItem('pharmacore_pos_tabs_v2', '{"tabs":[],"owner":"admin-cart"}'));
    await page.waitForTimeout(500);

    await page.clock.runFor(75_000);
    const lock = page.getByTestId('lock-screen');
    await expect(lock).toBeVisible({ timeout: 15_000 });
    await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/lock-e2e-ar.png` : undefined });

    // wrong password: stays locked
    await lock.getByLabel('كلمة المرور').fill('wrong-pass');
    await lock.getByRole('button', { name: 'فتح القفل' }).click();
    await expect(lock.getByRole('alert')).toBeVisible();
    await expect(lock).toBeVisible();

    await lock.getByLabel('كلمة المرور').fill('admin123');
    await lock.getByRole('button', { name: 'فتح القفل' }).click();
    await expect(lock).toHaveCount(0);
    await expect(page.getByRole('navigation')).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem('pharmacore_pos_tabs_v2'))).toContain('admin-cart');
    await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/unlocked-e2e-ar.png` : undefined });
  } finally {
    await put({ shared_device_mode: 'false' });
  }
});
