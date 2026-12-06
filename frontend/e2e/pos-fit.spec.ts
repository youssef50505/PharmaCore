import { test, expect, Page, APIRequestContext } from '@playwright/test';

// #1558: the register has to fit a pharmacy counter screen.
// - at 1366x768 and 1280x720 the Complete Sale (F9) button must be on screen without scrolling, because that is
//   the moment the cashier takes the money;
// - at 1024x768 the invoice table must scroll inside its own card (its columns reachable, not squeezed to
//   unreadable widths), and the page must not grow taller than the window because of it.

const VIEWPORTS = [
  { width: 1366, height: 768 },
  { width: 1280, height: 720 },
  { width: 1024, height: 768 },
];

let openedShiftId: number | null = null;
let ownerHeaders: Record<string, string> = {};

async function ensureShift(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
    openedShiftId = (await r.json()).id;
  }
  ownerHeaders = owner;
}

async function openPos(page: Page, width: number, height: number) {
  await page.setViewportSize({ width, height });
  await page.addInitScript(() => {
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_theme', 'light');
  });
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
}

async function addItem(page: Page, q = 'Panadol') {
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill(q);
  const first = page.locator('div.divide-y > div > button.flex-1').first();
  await expect(first).toBeVisible();
  await first.click();
  await page.keyboard.press('Escape');
}

const payButton = (page: Page) => page.getByRole('button', { name: /F9/ }).first();

test.describe('the register fits a counter screen', () => {
  test.beforeEach(async ({ request }) => {
    await ensureShift(request);
  });

  test.afterAll(async ({ request }) => {
    if (openedShiftId === null) return;
    const fig = await (await request.get('/api/shifts/current', { headers: ownerHeaders })).json();
    const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
    await request.post(`/api/shifts/${openedShiftId}/close`, {
      headers: ownerHeaders, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' },
    });
    openedShiftId = null;
  });

  for (const vp of VIEWPORTS) {
    test(`the pay action is on screen at ${vp.width}x${vp.height}`, async ({ page }) => {
      await openPos(page, vp.width, vp.height);
      await addItem(page);
      await addItem(page, 'Augmentin');

      const pay = payButton(page);
      await expect(pay).toBeVisible();
      const box = await pay.boundingBox();
      expect(box, 'the Complete Sale button has no box').not.toBeNull();
      // inside the window, with the whole button visible: a pay button half under the fold is a pay button missed
      expect(box!.y).toBeGreaterThanOrEqual(0);
      expect(box!.y + box!.height).toBeLessThanOrEqual(vp.height + 1);

      // the cashier takes the money in three places: what is due, the field they type into, and the pay action.
      // All three stay on screen at every counter size, whatever the breakdown above is doing.
      const paid = page.locator('#pos-amount-paid');
      await expect(paid).toBeVisible();
      const paidBox = await paid.boundingBox();
      expect(paidBox, 'the amount-paid field has no box').not.toBeNull();
      expect(paidBox!.y + paidBox!.height, 'the amount-paid field is below the fold').toBeLessThanOrEqual(vp.height + 1);

      const bar = page.locator('div.sticky.bottom-0').last();
      const barBox = await bar.boundingBox();
      expect(barBox, 'the tender bar has no box').not.toBeNull();
      expect(barBox!.y + barBox!.height, 'the tender bar is below the fold').toBeLessThanOrEqual(vp.height + 1);
      // and the net the cashier checks against is inside that bar, next to the pay action
      await expect(bar.getByText(/الصافي|Net|المطلوب من العميل|Customer pays/).first()).toBeVisible();
    });
  }

  test('at 1024x768 the invoice table scrolls inside its card instead of being cut', async ({ page }) => {
    await openPos(page, 1024, 768);
    await addItem(page);
    const scroller = page.locator('div.overflow-x-auto', { has: page.locator('table') }).first();
    const m = await scroller.evaluate((el) => ({
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
      overflowX: getComputedStyle(el).overflowX,
      tableMinWidth: getComputedStyle(el.querySelector('table')!).minWidth,
    }));
    expect(m.overflowX).toBe('auto');                       // the card scrolls, it does not clip
    expect(m.scrollWidth).toBeGreaterThan(m.clientWidth);    // there is something to scroll to
    expect(parseFloat(m.tableMinWidth)).toBeGreaterThanOrEqual(820);  // and the columns were not squeezed
    // scrolling the card reaches the last column (the page is RTL, so scrollLeft runs negative)
    const reached = await scroller.evaluate((el) => {
      el.scrollLeft = -el.scrollWidth;
      return Math.abs(el.scrollLeft) + el.clientWidth >= el.scrollWidth - 1;
    });
    expect(reached).toBe(true);
  });
});
