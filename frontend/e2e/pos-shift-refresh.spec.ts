import { test, expect } from '@playwright/test';

// The drawer page can open the shift while the till is already on screen (another tab, another person). The till
// used to keep the answer it read at mount and go on refusing to sell; it now re-reads the shift when it comes
// back into view.
test('the till re-reads the shift when it comes back into view', async ({ page, request }) => {
  await page.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  const nudge = page.getByRole('button', { name: /بعدين|Later/ });
  if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
  const menu = page.getByRole('button', { name: 'فتح القائمة' });
  if (await menu.isVisible().catch(() => false)) await menu.click();
  await page.getByRole('navigation').getByText('نقطة البيع (الكاشير)', { exact: true }).click();
  await expect(page.getByText(/أصناف الفاتورة/)).toBeVisible();

  // no shift yet: the till says so
  const banner = page.getByText(/لا يمكن إصدار فواتير قبل فتح شيفت/);
  await expect(banner).toBeVisible({ timeout: 10_000 });

  // the drawer page opens the shift while this till is on screen
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const open = await request.post('/api/shifts/open', {
    headers: { Authorization: `Bearer ${adm.access_token}` },
    data: { branch_id: 1, opening_cash: 500 },
  });
  expect(open.ok()).toBeTruthy();

  // coming back to the till re-reads it and the warning goes
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(banner).toHaveCount(0, { timeout: 10_000 });
});
