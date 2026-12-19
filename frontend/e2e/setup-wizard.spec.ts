import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test, expect } from './fixtures';

/**
 * First-run setup wizard (lane F regression).
 * This spec needs an EMPTY database (no demo seed): run it against a backend
 * started WITHOUT PHARMACORE_DEMO_DATA. With a seeded DB the wizard correctly
 * stays hidden, so the demo suite skips it (see the skip guard below).
 */
test('first-run setup wizard bootstraps the pharmacy and signs the owner in', async ({ page, request }) => {
  const state = await (await request.get('/api/setup/state')).json().catch(() => null);
  test.skip(!state || state.needs_setup !== true, 'needs an empty database (run without PHARMACORE_DEMO_DATA)');

  // The first-run writes are guarded by a one-time code the server prints on its console (#1975). The test runs on the
  // same machine as the server, so it reads the file that code is written to - the same way the person installing the
  // server reads the console. Without it "Finish & start" answers 403 setup_token_required and the wizard never ends.
  const tokenFile = fileURLToPath(new URL('../../backend/data/.setup_token', import.meta.url));
  const setupCode = fs.readFileSync(tokenFile, 'utf8').trim();
  await page.addInitScript((code) => {
    localStorage.setItem('pharmacore_lang', 'en');
    sessionStorage.setItem('pharmacore_setup_code', code);  // the key SetupWizard reads (setupCode.ts)
  }, setupCode);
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
