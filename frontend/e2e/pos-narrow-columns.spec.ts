import { test, expect, APIRequestContext, Page } from './fixtures';
import { addItem } from './posSearch';
import { cashierMedicines, cashierMedicineNamesOrFail } from './helpers';

// At 1024 the invoice table used to be wider than its card: the stock column was cut at the screen edge
// with nothing to show the table scrolled. The cashier needs box/strip/tablet on the narrow screen, so the
// columns that only matter on the invoice (discount, batch/expiry, stock) are hidden there instead.
async function ensureShift(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
  return { branchId: adm.user.branch_id as number, headers: owner as Record<string, string> };
}

async function openPosWithLine(page: Page, w: number, h: number, term: string) {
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
  await addItem(page, term);
}

const visibleHeads = (page: Page) =>
  page.locator('thead th').evaluateAll((ths) =>
    ths.filter((t) => (t as HTMLElement).offsetParent !== null).map((t) => (t as HTMLElement).innerText.trim()).filter(Boolean));

test('1024: invoice table fits its card and keeps box/strip/tablet', async ({ page, request }) => {
  const till = await ensureShift(request);
  const [name] = await cashierMedicineNamesOrFail(request, till.branchId, till.headers);
  await openPosWithLine(page, 1024, 768, name);

  // the table no longer overflows the card, so nothing is cut at the screen edge
  const box = await page.getByTestId('pos-cart-scroller').evaluate((el) => ({ cw: el.clientWidth, sw: el.scrollWidth }));
  expect(box.sw).toBeLessThanOrEqual(box.cw + 1);

  // box, strip and tablet are all there: at this width the line is a card (#2696), so they are the three fields on
  // its first row rather than three table columns
  const row = page.locator('[data-testid="pos-cart-scroller"] .pos-card').first();
  await expect(row.locator('input[data-c="0"], input[data-c="1"], input[data-c="2"]')).toHaveCount(3);

  // and each one still takes a quantity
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
  const till = await ensureShift(request);
  const [name] = await cashierMedicineNamesOrFail(request, till.branchId, till.headers);
  await openPosWithLine(page, 1366, 768, name);
  expect(await visibleHeads(page)).toEqual([
    '#', 'الكود', 'الصنف', 'علبة', 'شريط', 'قرص', 'السعر', 'خصم (قيمة / %)', 'الإجمالي', 'تشغيلة / صلاحية', 'الرصيد',
  ]);
});

test('1024: a medicine sold by box, strip and tablet takes all three quantities', async ({ page, request }) => {
  await ensureShift(request);
  // the demo catalogue ships every medicine at one strip of one tablet, so the strip and tablet cells are
  // closed on all of them. Give this one real counts through the product's own endpoint, then sell it.
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const auth = { Authorization: `Bearer ${adm.access_token}` };
  // the till's own list for this branch, so the medicine this spec edits is one the cashier can actually see (#2333)
  const meds = await cashierMedicines<any>(request, adm.user.branch_id, auth);
  // the same medicine this test then sells: it is the one whose strip and tablet cells are opened here
  const target = meds.find((m) => !m.controlled_class) ?? meds[0];
  expect(target, 'الصيدلية ملهاش أدوية في الـseed').toBeTruthy();
  const put = await request.put(`/api/medicines/${target.id}`, {
    headers: auth,
    data: { ...target, strips_per_box: 2, tablets_per_strip: 12 },
  });
  expect(put.ok()).toBeTruthy();

  await openPosWithLine(page, 1024, 768, target.name_en);
  const row = page.locator('[data-testid="pos-cart-scroller"] .pos-card').first();
  const strip = row.locator('input').nth(1);
  const tablet = row.locator('input').nth(2);
  await expect(strip).toBeEnabled();
  await expect(tablet).toBeEnabled();
  for (const [input, qty] of [[strip, '2'], [tablet, '3']] as const) {
    await input.click();
    await input.press('Control+a');
    await input.pressSequentially(qty, { delay: 20 });
    await expect.poll(() => input.inputValue()).toBe(qty);
  }
});
