import { expect, test } from '@playwright/test';

// Shared computer: the screen locks, someone else walks up, switches with their PIN, and works.
test('lock screen then switch user with a PIN', async ({ page, request }) => {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const setMode = (v: string) => request.put('/api/settings', { headers: owner, data: { settings: { shared_device_mode: v } } });
  try {
    await setMode('true');
    const cash = await (await request.post('/api/auth/login', { data: { username: 'cashier', password: 'cash123' } })).json();
    await request.put('/api/auth/pin', { headers: { Authorization: `Bearer ${cash.access_token}` }, data: { current_password: 'cash123', pin: '4821' } });

    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('admin');
    await page.locator('input[type="password"]').first().fill('admin123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });

    // shared mode is live once the PIN nudge shows (the owner has no PIN yet); skip it
    await page.getByRole('button', { name: 'بعدين' }).click();

    // lock the work session on the server, then the next API call shows the lock screen
    await page.evaluate(async () => {
      await fetch('/api/sessions/lock', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${localStorage.getItem('pharmacore_token')}` }, body: '{}' });
      window.dispatchEvent(new Event('pharmacore:session-locked'));
    });
    await expect(page.getByText('الشاشة مقفولة')).toBeVisible();
    await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/lock-screen-ar.png` : undefined });
    await expect(page.getByRole('button', { name: 'إنهاء شغلي' })).toBeVisible();

    await page.getByRole('button', { name: 'تبديل المستخدم' }).last().click();
    const dialog = page.getByRole('dialog', { name: 'تبديل المستخدم' });
    await expect(dialog).toBeVisible();
    await dialog.getByText(cash.user.full_name_ar).click();
    for (const d of ['4', '8', '2', '1']) await dialog.getByRole('button', { name: d, exact: true }).click();
    await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/lock-switch-pin-ar.png` : undefined });
    await dialog.getByRole('button', { name: 'دخول' }).click();

    await expect(page.getByText('الشاشة مقفولة')).toHaveCount(0);
    await expect(page.getByRole('navigation').locator('xpath=..').getByText(cash.user.full_name_ar).first()).toBeVisible();
    await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/lock-switch-done-ar.png` : undefined });
  } finally {
    await setMode('false');
  }
});
