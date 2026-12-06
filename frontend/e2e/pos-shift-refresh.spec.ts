import { test, expect } from '@playwright/test';

// The drawer page can open the shift while the till is already on screen (another tab, another person). The till
// used to keep the answer it read at mount and go on refusing to sell; it now re-reads the shift when it comes
// back into view. The test starts from a branch with no open shift, so it closes whatever the shared e2e database
// left behind instead of assuming a clean state.
async function closeOpenShifts(request: any) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const auth = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current?branch_id=1', { headers: auth })).json();
  for (const s of cur.open_shifts || []) {
    // a leftover drawer has sales in it, so its expected cash is not the float: give the difference a reason,
    // which is what the close asks for, instead of pretending the count matched
    const r = await request.post(`/api/shifts/${s.id}/close`, {
      headers: auth,
      data: { counted_cash: 500, difference_reason: 'e2e setup', close_reason: 'e2e setup' },
    });
    if (!r.ok()) throw new Error(`could not close shift ${s.id}: ${r.status()} ${await r.text()}`);
  }
  return auth;
}

test('the till re-reads the shift when it comes back into view', async ({ page, request }) => {
  const auth = await closeOpenShifts(request);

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

  // no shift: the till says so, and the warning is addressed by a fixed hook rather than by its wording
  const warning = page.getByTestId('pos-shift-warning');
  await expect(warning).toBeVisible({ timeout: 10_000 });

  // the drawer page opens the shift while this till is on screen
  const open = await request.post('/api/shifts/open', { headers: auth, data: { branch_id: 1, opening_cash: 500 } });
  expect(open.ok()).toBeTruthy();

  // coming back to the till re-reads it and the warning goes
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(warning).toHaveCount(0, { timeout: 10_000 });
});
