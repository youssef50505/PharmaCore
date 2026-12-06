import { expect, test } from '@playwright/test';

// The audit viewer shows which branch each action happened in, and can filter refused attempts.
test('audit viewer has a Branch column and a refused-attempts filter (Arabic)', async ({ page, request }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  // A cashier hits an owner-only endpoint: one refused-attempt row appears in the trail.
  const cl = await request.post('http://127.0.0.1:8000/api/auth/login', { data: { username: 'cashier', password: 'cash123' } });
  const tok = (await cl.json()).access_token;
  const denied = await request.get('http://127.0.0.1:8000/api/security/audit-logs', { headers: { Authorization: `Bearer ${tok}` } });
  expect(denied.status()).toBe(403);

  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('navigation').getByText('الأمان والنسخ الاحتياطي', { exact: true }).click();
  await expect(page.getByRole('columnheader', { name: 'الفرع' })).toBeVisible({ timeout: 15_000 });
  await page.locator('select').filter({ hasText: 'كل الأنشطة' }).selectOption('denied');
  await page.getByRole('button', { name: 'بحث', exact: true }).click();
  await expect(page.locator('tbody span', { hasText: 'محاولة دخول مرفوضة' }).first()).toBeVisible({ timeout: 15_000 });
  // no timer before the screenshot: the assertion above already proved the row is rendered
  await page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/audit-branch-denied-ar.png` : undefined, fullPage: true });
});
