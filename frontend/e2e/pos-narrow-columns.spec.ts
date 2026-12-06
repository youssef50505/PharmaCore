import { test, expect, APIRequestContext, Page } from '@playwright/test';

// At 1024 the invoice table used to be wider than its card: the stock column was cut at the screen edge
// with nothing to show the table scrolled. The cashier needs box/strip/tablet on the narrow screen, so the
// columns that only matter on the invoice (discount, batch/expiry, stock) are hidden there instead.
async function ensureShift(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
}

async function openPosWithLine(page: Page, w: number, h: number) {
  await page.setViewportSize({ width: w, height: h });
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
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill('Panadol');
  await page.locator('div.divide-y > div > button.flex-1').first().click();
  await page.keyboard.press('Escape');
}

const visibleHeads = (page: Page) =>
  page.locator('thead th').evaluateAll((ths) =>
    ths.filter((t) => (t as HTMLElement).offsetParent !== null).map((t) => (t as HTMLElement).innerText.trim()).filter(Boolean));

test('1024: invoice table fits its card and keeps box/strip/tablet', async ({ page, request }) => {
  await ensureShift(request);
  await openPosWithLine(page, 1024, 768);

  // the table no longer overflows the card, so nothing is cut at the screen edge
  const box = await page.getByTestId('pos-cart-scroller').evaluate((el) => ({ cw: el.clientWidth, sw: el.scrollWidth }));
  expect(box.sw).toBeLessThanOrEqual(box.cw + 1);

  // box, strip and tablet are all there
  expect(await visibleHeads(page)).toEqual(['#', 'الكود', 'الصنف', 'علبة', 'شريط', 'قرص', 'السعر', 'الإجمالي']);

  // and each one still takes a quantity
  const row = page.locator('tbody tr').first();
  for (const i of [0, 1, 2]) {
    const input = row.locator('input').nth(i);
    await expect(input).toBeVisible();
    // a medicine may be sold only by the box: the strip and tablet fields are then disabled by its own unit
    // setup, which this fix does not touch. An enabled field must take the typed quantity.
    if (await input.isEnabled()) {
      const before = await input.inputValue();
      await input.click();
      await input.press('Control+a');
      await input.pressSequentially('2', { delay: 20 });
      await expect.poll(() => input.inputValue()).not.toBe(before);
    }
  }
  // the box column always takes a quantity
  await expect(row.locator('input').first()).toBeEnabled();
});

test('1366: the invoice columns are back', async ({ page, request }) => {
  await ensureShift(request);
  await openPosWithLine(page, 1366, 768);
  expect(await visibleHeads(page)).toEqual([
    '#', 'الكود', 'الصنف', 'علبة', 'شريط', 'قرص', 'السعر', 'خصم (قيمة / %)', 'الإجمالي', 'تشغيلة / صلاحية', 'الرصيد',
  ]);
});
