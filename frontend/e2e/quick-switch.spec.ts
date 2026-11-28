import { expect, test } from '@playwright/test';

// Shared computer: owner is on, the cashier switches in with a PIN, the owner cart stays parked.
test('quick user switch with PIN keeps carts per user', async ({ page, request }) => {
  const cashier = await (await request.post('/api/auth/login', { data: { username: 'cashier', password: 'cash123' } })).json();
  const auth = { Authorization: `Bearer ${cashier.access_token}` };
  const set = await request.put('/api/auth/pin', { headers: auth, data: { current_password: 'cash123', pin: '4821' } });
  expect(set.ok()).toBeTruthy();

  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.evaluate(() => localStorage.setItem('pharmacore_pos_tabs_v2', '{"tabs":[],"owner":"admin-cart"}'));

  await page.getByLabel('تبديل المستخدم').first().click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/switch-roster-ar.png` : undefined });
  await page.getByRole('dialog').getByText(cashier.user.full_name_ar).click();
  for (const d of ['4', '8', '2', '1']) await page.getByRole('dialog').getByRole('button', { name: d, exact: true }).click();
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/switch-pin-ar.png` : undefined });
  await page.getByRole('dialog').getByRole('button', { name: 'دخول' }).click();

  await expect(page.getByRole('navigation').locator('xpath=..').getByText(cashier.user.full_name_ar).first()).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('pharmacore_pos_tabs_v2'))).toBeNull();
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/switched-ar.png` : undefined });
});
