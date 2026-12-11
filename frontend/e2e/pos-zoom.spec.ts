import { test, expect } from './fixtures';
import { addItem } from './posSearch';
import { cashierMedicineNamesOrFail } from './helpers';

// POS-ZOOM-01 (#2693): the till at the 130% ceiling. The staff who cannot read the register at 100% zoom in, and the one thing
// that must never happen is that the thing they zoom in to reach - the Complete Sale button - ends up off the screen.
// The numbers here are read from the live layout, not from the class names: a bar that is in the DOM but below the fold
// is the bug this guards.
test('at 130% the tender bar and the zoom control are still on the screen, and the page itself does not scroll', async ({ page, request }) => {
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
  try {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.addInitScript(() => {
      localStorage.setItem('pharmacore_lang', 'en');
      localStorage.setItem('pharmacore_zoom_pct', '130');
    });
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('admin');
    await page.locator('input[type="password"]').first().fill('admin123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    const nudge = page.getByRole('button', { name: /Later|بعدين/ });
    if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
    await page.getByRole('navigation').getByText('Point of Sale (POS)', { exact: true }).click();
    await expect(page.getByText('Invoice items (0)')).toBeVisible({ timeout: 20_000 });
    const names = await cashierMedicineNamesOrFail(request, branchId, owner);
    await addItem(page, names[0]);

    // the level that was asked for is the level on the page
    await expect(page.getByTestId('zoom-level')).toHaveText('130%');
    const page_ = await page.evaluate(() => ({
      zoom: document.documentElement.style.zoom,
      scrollH: document.documentElement.scrollHeight,
      innerH: window.innerHeight,
    }));
    expect(page_.zoom).toBe('1.3');
    // the page is one screen tall: what scrolls is the invoice list, not the whole till
    expect(page_.scrollH, 'the page itself must not scroll at 130%').toBeLessThanOrEqual(page_.innerH);

    // the two things the cashier has to reach, measured where they are drawn
    const pay = page.getByRole('button', { name: /Complete Sale/ }).first();
    const payBox = await pay.boundingBox();
    expect(payBox, 'the Complete Sale button is laid out').toBeTruthy();
    expect(payBox!.y + payBox!.height, 'Complete Sale is on the screen at 130%').toBeLessThanOrEqual(page_.innerH);
    const zoomIn = page.getByTestId('zoom-in');
    await expect(zoomIn).toBeVisible();
    const zoomBox = await zoomIn.boundingBox();
    expect(zoomBox!.y + zoomBox!.height, 'the A+ control is on the screen at 130%').toBeLessThanOrEqual(page_.innerH);

    // and pressing A- takes it down one notch and remembers it
    await page.getByTestId('zoom-out').click();
    await expect(page.getByTestId('zoom-level')).toHaveText('120%');
    expect(await page.evaluate(() => localStorage.getItem('pharmacore_zoom_pct'))).toBe('120');
  } finally {
    if (opened !== null) {
      const fig = await (await request.get('/api/shifts/current', { headers: owner })).json();
      const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
      await request.post(`/api/shifts/${opened}/close`, { headers: owner, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' } });
    }
  }
});
