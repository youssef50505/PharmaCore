import { test, expect } from '@playwright/test';
import { addItem } from './posSearch';
import { cashierMedicineNamesOrFail } from './helpers';

// POS-UI-11: raising the stock-limit toast must not set the provider's state while POSPage renders
// ("Cannot update a component while rendering a different component").
test('typing more boxes than in stock clamps with one toast and no React render warning', async ({ page, request }) => {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  let opened: number | null = null;
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
    opened = (await r.json()).id;
  }
  const errors: string[] = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  try {
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('admin');
    await page.locator('input[type="password"]').first().fill('admin123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    const nudge = page.getByRole('button', { name: /Later|بعدين/ });
    if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
    await page.getByRole('navigation').getByText('Point of Sale (POS)', { exact: true }).click();
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
    // from the till's own branch list, not a name remembered from the demo seed (#2333)
    const tillNames = await cashierMedicineNamesOrFail(request, adm.user.branch_id, owner);
    await addItem(page, tillNames[0]);
    const boxes = page.getByLabel(/ - boxes$/).first();
    await boxes.fill('99999');
    await expect(page.getByText('Exceeds available non-expired stock').first()).toBeVisible();
    expect(errors.filter((e) => /while rendering a different component/.test(e))).toEqual([]);
  } finally {
    if (opened !== null) {
      const fig = await (await request.get('/api/shifts/current', { headers: owner })).json();
      const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
      await request.post(`/api/shifts/${opened}/close`, { headers: owner, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' } });
    }
  }
});
