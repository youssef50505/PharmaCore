import { test, expect } from '@playwright/test';

/**
 * First-run setup wizard (lane F regression).
 * This spec needs an EMPTY database (no demo seed): run it against a backend
 * started WITHOUT PHARMACORE_DEMO_DATA. With a seeded DB the wizard correctly
 * stays hidden, so the demo suite skips it (see the skip guard below).
 */
test('first-run setup wizard bootstraps the pharmacy and signs the owner in', async ({ page, request }) => {
  const state = await (await request.get('/api/setup/state')).json().catch(() => null);
  test.skip(!state || state.needs_setup !== true, 'needs an empty database (run without PHARMACORE_DEMO_DATA)');

  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
  await page.goto('/');

  // wizard replaces the login screen on a fresh deployment
  await expect(page.getByText('Pharmacy & branch')).toBeVisible({ timeout: 30_000 });
  await page.getByPlaceholder('Pharmacy name (Arabic)').fill('صيدلية الاختبار');
  await page.getByPlaceholder('Pharmacy name (English)').fill('Test Pharmacy');
  await page.getByRole('button', { name: 'Next' }).click();

  await page.getByPlaceholder('Username').fill('owner1');
  await page.getByPlaceholder('Owner name (Arabic)').fill('مالك الاختبار');
  await page.getByPlaceholder('Owner name (English)').fill('Test Owner');
  await page.getByLabel('Password (min 8 chars)').fill('owner12345');
  await page.getByRole('button', { name: 'Next' }).click();

  await expect(page.getByPlaceholder('Currency (e.g. EGP)')).toHaveValue('EGP');
  await page.getByRole('button', { name: 'Finish & start' }).click();

  // signed in as the new owner on the dashboard
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId('owner-kpi')).toBeVisible({ timeout: 30_000 });

  // the wizard is one-shot: it must not come back
  const after = await (await request.get('/api/setup/state')).json();
  expect(after.needs_setup).toBe(false);
});
