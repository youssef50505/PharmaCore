import { test, expect } from './fixtures';
import { addItem } from './posSearch';
import { cashierMedicineNamesOrFail } from './helpers';

// POS-UI-11: raising the stock-limit toast must not set the provider's state while POSPage renders
// ("Cannot update a component while rendering a different component").
test('typing more boxes than in stock clamps with one toast and no React render warning', async ({ page, request }) => {
  // The login is asserted before anything is read from its body: under a saturated runner the body can arrive
  // without `user`, and `adm.user.branch_id` then throws a TypeError that has nothing to do with this test (#2618).
  const login = await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  expect(login.ok(), 'the admin login must succeed before the spec reads the user from it').toBeTruthy();
  const adm = await login.json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const branchId = adm.user?.branch_id;
  expect(branchId, 'the login response carries the user and its branch').toBeTruthy();
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  let opened: number | null = null;
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: branchId, opening_cash: 500 } });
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
    // The till is ready when its first paint is there, and a saturated runner takes longer than the 5s default: this
    // wait is about the page loading, not about the stock clamp the test is here for (#2618).
    await expect(page.getByText('Invoice items (0)')).toBeVisible({ timeout: 20_000 });
    // from the till's own branch list, not a name remembered from the demo seed (#2333)
    const tillNames = await cashierMedicineNamesOrFail(request, adm.user.branch_id, owner);
    await addItem(page, tillNames[0]);
    const boxes = page.getByLabel(/ - boxes$/).first();
    // The clamp is decided by the server: the quantity goes up, the line price comes back clamped, and only then does
    // the toast render. Waiting for that response and then asserting the toast is the difference between testing the
    // clamp and racing it (#2618, #2577). A fill that fires no request leaves the wait resolved rather than hanging.
    const clamp = page
      .waitForResponse((r) => r.url().includes('/api/sales/line-price') && r.request().method() === 'GET', { timeout: 20_000 })
      .catch(() => null);
    await boxes.fill('99999');
    await clamp;
    // #2683: the toast names the number the field landed on, in the unit the cashier typed, instead of a bare
    // "exceeds available stock". The number itself is the seed's business, the sentence is the contract.
    const toast = page.getByText(/Only \d+ box\(es\) available, so the quantity was cut to what the shelf has\./).first();
    await expect(toast).toBeVisible({ timeout: 20_000 });
    // and the number in the sentence is the number the column is showing. This spec drives the English till (its nav
    // and column labels are English locators), so the Arabic sentence is not reached here; the figure is the part that
    // has to agree in both languages, and it is checked against the field rather than against the words.
    const landed = await boxes.inputValue();
    expect(await toast.innerText()).toContain(landed);
    expect(errors.filter((e) => /while rendering a different component/.test(e))).toEqual([]);
  } finally {
    if (opened !== null) {
      const fig = await (await request.get('/api/shifts/current', { headers: owner })).json();
      const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
      await request.post(`/api/shifts/${opened}/close`, { headers: owner, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' } });
    }
  }
});
