import { test, expect, Page, APIRequestContext } from './fixtures';
import { addItem } from './posSearch';
import { cashierMedicines, cashierMedicineNamesOrFail } from './helpers';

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
let ownerBranchId: number | null = null;

async function ensureShift(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  ownerBranchId = adm.user.branch_id;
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
    test(`the pay action is on screen at ${vp.width}x${vp.height}`, async ({ page, request }) => {
      await openPos(page, vp.width, vp.height);
      // two items the cashier can actually search: names typed by hand only land on the demo catalogue, and the
      // register searches the till's own branch list (#2333). Plain names, so the query is not a regex accident.
      expect(ownerBranchId, 'the owner branch is known before the till is opened').not.toBeNull();
      const till = await cashierMedicines<any>(request, ownerBranchId!, ownerHeaders);
      const names = Array.from(new Set(till
        // a plain, uncontrolled, over-the-counter name: the pay button is what this spec measures, and a controlled
        // medicine opens its own dialog on the way there
        .filter((m: any) => !m.controlled_class && !m.requires_prescription && Number(m.selling_price) > 0)
        .map((m: any) => m.name_en as string)
        .filter((n: string) => Boolean(n) && /^[A-Za-z][A-Za-z0-9 .-]*$/.test(n))));
      expect(names.length, 'the till list has at least two plain medicine names').toBeGreaterThanOrEqual(2);
      await addItem(page, names[0]);
      await addItem(page, names[1]);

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

  test('at 1024x768 the invoice table fits its card and keeps the units a cashier sells', async ({ page, request }) => {
    await openPos(page, 1024, 768);
    const [name] = await cashierMedicineNamesOrFail(request, ownerBranchId!, ownerHeaders);
    await addItem(page, name);
    const scroller = page.getByTestId('pos-cart-scroller');
    const m = await scroller.evaluate((el) => ({
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
      overflowX: getComputedStyle(el).overflowX,
    }));
    expect(m.overflowX).toBe('auto');                          // the card can still scroll as a last resort
    expect(m.scrollWidth).toBeLessThanOrEqual(m.clientWidth + 1); // but on a 1024 counter screen it does not need to
    // box, strip and tablet are how the cashier sells; they stay, as the three fields on the line's first row
    // (#2696: at this width the line is a card, not a grid, so there is no header row to read them off)
    const units = page.getByTestId('pos-cart-scroller').getByRole('textbox');
    await expect(units).toHaveCount(3);
    for (const label of [/ - العلب$/, / - الشرائط$/, / - الأقراص$/]) {
      await expect(page.getByLabel(label).first()).toBeVisible();
    }
  });
});
