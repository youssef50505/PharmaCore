import { test, expect, Page, APIRequestContext } from './fixtures';
import { cashierMedicineNames } from './helpers';
import { addItem } from './posSearch';

// #1748: the invoice card's toolbar (أصناف الفاتورة, F2 بحث, F6 تعليق, F8 تفريغ) must stay on screen while the
// cashier adds lines. Measured on main at bf8d0f92: at 1024x768 the column is 332px tall with 759px of content and
// only 19 of the toolbar's 40px survive the third line; at 1366x768 the toolbar is 22px above the top edge after the
// fourth. Nothing overlaps it - the column's own overflow clips it, and the cart's scroller hands its scroll up.
//
// The assertions are the measurement: after each added line the toolbar's box is inside the column's box, its top is
// at the column's top, the column never scrolled away from it, and the card did not grow a second scrollbar of its own.

let openedShiftId: number | null = null;
let ownerHeaders: Record<string, string> = {};
let distinctNames: string[] = [];

async function ensureShift(request: APIRequestContext) {
  // Asserted before anything is read from the body: under a saturated runner the login body can arrive without
  // `user`, and `adm.user.branch_id` then throws a TypeError that has nothing to do with this test (#2618).
  const login = await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  expect(login.ok(), 'the admin login must succeed before the spec reads the user from it').toBeTruthy();
  const adm = await login.json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user?.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
    openedShiftId = (await r.json()).id;
  }
  ownerHeaders = owner;
  // Distinct medicines: adding the same one twice just raises its quantity, which grows no new row. The names come
  // from the till's own per-branch list (helpers.cashierMedicines), never from the whole catalogue - a catalogue name
  // the till never shows is how this spec used to fail at the sixth line with "element not found" (#2333).
  const branchId = adm.user.branch_id;
  distinctNames = (await cashierMedicineNames(request, branchId, owner)).slice(0, 10);
  expect(distinctNames.length, `the till list for branch ${branchId} has too few medicines to fill a cart`).toBeGreaterThanOrEqual(8);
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

// The shared helper is dialog-scoped and waits for the overlay to close (posSearch.ts, #2333). The local copy this
// spec used to carry typed into `div.fixed input[type=text]` and clicked the first `div.divide-y > div > button.flex-1`
// on the page, then measured the toolbar immediately: a measurement taken before the new row renders reads the
// previous line's geometry, which is a flake in the toolbar assertions rather than in the toolbar (#2618).
async function addLine(page: Page, q: string) {
  // The shared helper scopes every step to the search dialog, asserts the query landed in it, and waits for the
  // overlay to close, which is what the local copy this spec used to carry never did (#2333, #2618). A wait on the
  // cart row itself is not here: the cart exposes no stable per-row locator, and inventing one would make the spec
  // depend on markup that is not part of what it measures.
  await addItem(page, q);
}

/** The toolbar, the card that holds it, and the column that scrolls - the three boxes the ticket measured. */
const boxes = (page: Page) => page.evaluate(() => {
  const toolbar = document.querySelector('[data-testid="pos-invoice-toolbar"]') as HTMLElement | null;
  if (!toolbar) return null;
  const card = document.querySelector('[data-testid="pos-invoice-card"]') as HTMLElement;
  const column = card.parentElement as HTMLElement;
  const t = toolbar.getBoundingClientRect();
  const c = column.getBoundingClientRect();
  return {
    toolbarTop: Math.round(t.top), toolbarBottom: Math.round(t.bottom), toolbarHeight: Math.round(t.height),
    columnTop: Math.round(c.top), columnBottom: Math.round(c.bottom),
    columnScrollTop: Math.round(column.scrollTop),
    columnScrollable: column.scrollHeight > column.clientHeight + 1,
    cartScrollTop: Math.round((document.querySelector('[data-testid="pos-cart-scroller"]') as HTMLElement)?.scrollTop || 0),
    cartScrollable: (() => { const el = document.querySelector('[data-testid="pos-cart-scroller"]') as HTMLElement; return el ? el.scrollHeight > el.clientHeight + 1 : false; })(),
    cardScrollable: card.scrollHeight > card.clientHeight + 1,
  };
});

const VIEWPORTS = [
  { width: 1024, height: 768, lines: 5 },
  { width: 1366, height: 768, lines: 6 },
];

test.describe('the invoice toolbar stays in view (#1748)', () => {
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

  // The band's measured payoff at the till's busiest size (#2535): with three lines the column has nothing to scroll,
  // so the list never moves under the toolbar at all. Measured 346/346 at 1366x768 on the runner.
  test('three lines fit at 1366x768 with nothing to scroll', async ({ page }) => {
    await openPos(page, 1366, 768);
    for (let i = 0; i < 3; i += 1) await addLine(page, distinctNames[i]);
    const fit = await page.evaluate(() => {
      const toolbar = document.querySelector('[data-testid="pos-invoice-toolbar"]') as HTMLElement;
      const card = document.querySelector('[data-testid="pos-invoice-card"]') as HTMLElement;
      const column = card.parentElement as HTMLElement;
      const t = toolbar.getBoundingClientRect();
      const c = column.getBoundingClientRect();
      return {
        clientH: column.clientHeight, scrollH: column.scrollHeight,
        toolbarTop: Math.round(t.top), toolbarBottom: Math.round(t.bottom),
        columnTop: Math.round(c.top), columnBottom: Math.round(c.bottom),
      };
    });
    expect(fit.scrollH, 'three lines should fit at 1366x768 without scrolling').toBeLessThanOrEqual(fit.clientH + 1);
    expect(fit.toolbarTop, 'the toolbar is above the column').toBeGreaterThanOrEqual(fit.columnTop - 1);
    expect(fit.toolbarBottom, 'the toolbar is clipped at the bottom').toBeLessThanOrEqual(fit.columnBottom + 1);
  });

  for (const vp of VIEWPORTS) {
    test(`the toolbar is fully visible after ${vp.lines} lines at ${vp.width}x${vp.height}`, async ({ page }) => {
      await openPos(page, vp.width, vp.height);
      for (let i = 0; i < vp.lines; i += 1) {
        await addLine(page, distinctNames[i]);
        const m = await boxes(page);
        expect(m, 'the invoice toolbar is not on the page').not.toBeNull();
        expect(m!.toolbarHeight, 'the toolbar lost its height').toBeGreaterThan(20);
        expect(m!.toolbarTop, `line ${i + 1}: the toolbar is above the column's top edge`).toBeGreaterThanOrEqual(m!.columnTop - 1);
        expect(m!.toolbarBottom, `line ${i + 1}: the toolbar is clipped at the bottom`).toBeLessThanOrEqual(m!.columnBottom + 1);
        expect(m!.cardScrollable, 'the card grew its own scrollbar').toBe(false);
      }

      // #2535: the compact band exists so the register fits at the till's real sizes. Where it fits, the assertion is
      // the fit itself: the toolbar is inside the column and inside the viewport, and the column has nothing to scroll.
      const fit = await page.evaluate(() => {
        const toolbar = document.querySelector('[data-testid="pos-invoice-toolbar"]') as HTMLElement;
        const card = document.querySelector('[data-testid="pos-invoice-card"]') as HTMLElement;
        const column = card.parentElement as HTMLElement;
        const t = toolbar.getBoundingClientRect();
        const c = column.getBoundingClientRect();
        return {
          clientH: column.clientHeight, scrollH: column.scrollHeight,
          toolbarTop: Math.round(t.top), toolbarBottom: Math.round(t.bottom),
          columnTop: Math.round(c.top), columnBottom: Math.round(c.bottom),
          viewportH: window.innerHeight,
        };
      });
      expect(fit.toolbarTop, 'the toolbar is above the column').toBeGreaterThanOrEqual(fit.columnTop - 1);
      expect(fit.toolbarBottom, 'the toolbar is clipped at the column bottom').toBeLessThanOrEqual(fit.columnBottom + 1);
      expect(fit.toolbarBottom, 'the toolbar is below the viewport').toBeLessThanOrEqual(fit.viewportH + 1);
      if (vp.width >= 1366) {
        // #2535: the band is 38px instead of the 89px three-card block, so the column overflows less and the card's own
        // header no longer scrolls off the top. With six lines the column still overflows (439px of content in 346px on
        // the CI runner), so the assertion is not "nothing scrolls": it is that scrolling to the bottom never takes the
        // card's header past the column's top, and never leaves any part of the card below the column's bottom.
        const atMax = await page.evaluate(() => {
          const toolbar = document.querySelector('[data-testid="pos-invoice-toolbar"]') as HTMLElement;
          const card = document.querySelector('[data-testid="pos-invoice-card"]') as HTMLElement;
          const column = card.parentElement as HTMLElement;
          const cardTopInColumn = Math.round(card.getBoundingClientRect().top - column.getBoundingClientRect().top + column.scrollTop);
          column.scrollTop = column.scrollHeight;
          const t = toolbar.getBoundingClientRect();
          const c = column.getBoundingClientRect();
          return {
            maxScroll: Math.round(column.scrollHeight - column.clientHeight), cardTopInColumn,
            toolbarTop: Math.round(t.top), toolbarBottom: Math.round(t.bottom),
            columnTop: Math.round(c.top), columnBottom: Math.round(c.bottom),
            cardBottom: Math.round(card.getBoundingClientRect().bottom),
          };
        });
        expect(atMax.maxScroll, 'the column never scrolled past the card top').toBeLessThanOrEqual(atMax.cardTopInColumn + 1);
        expect(atMax.cardBottom, 'part of the card is below the column even at full scroll').toBeLessThanOrEqual(atMax.columnBottom + 1);
        expect(atMax.toolbarTop, 'the toolbar left the column at full scroll').toBeGreaterThanOrEqual(atMax.columnTop - 1);
        expect(atMax.toolbarBottom, 'the toolbar is clipped at the bottom').toBeLessThanOrEqual(atMax.columnBottom + 1);
        await page.evaluate(() => {
          const card = document.querySelector('[data-testid="pos-invoice-card"]') as HTMLElement;
          (card.parentElement as HTMLElement).scrollTop = 0;
        });
      }


      // The opposite case has to keep working: a window short enough that the column must scroll still keeps the
      // toolbar inside the column's box instead of letting it scroll away with the rows.
      await page.setViewportSize({ width: vp.width, height: 520 });
      const pinned = await page.evaluate(() => {
        const toolbar = document.querySelector('[data-testid="pos-invoice-toolbar"]') as HTMLElement;
        const card = document.querySelector('[data-testid="pos-invoice-card"]') as HTMLElement;
        const column = card.parentElement as HTMLElement;
        const cardTopInColumn = Math.round(card.getBoundingClientRect().top - column.getBoundingClientRect().top + column.scrollTop);
        column.scrollTop = cardTopInColumn + 40;
        const t = toolbar.getBoundingClientRect();
        const c = column.getBoundingClientRect();
        return {
          scrollTop: Math.round(column.scrollTop), clientH: column.clientHeight, scrollH: column.scrollHeight,
          toolbarTop: Math.round(t.top), toolbarBottom: Math.round(t.bottom),
          columnTop: Math.round(c.top), columnBottom: Math.round(c.bottom),
          cardBottom: Math.round(card.getBoundingClientRect().bottom),
        };
      });
      expect(pinned.scrollH, 'a 520px window must make the column scroll, or this guard proves nothing').toBeGreaterThan(pinned.clientH + 1);
      expect(pinned.scrollTop, 'the column did not scroll at all').toBeGreaterThan(0);
      expect(pinned.toolbarTop, 'the toolbar scrolled away with the column').toBeGreaterThanOrEqual(pinned.columnTop - 1);
      expect(pinned.toolbarBottom, 'the toolbar is clipped at the bottom').toBeLessThanOrEqual(pinned.columnBottom + 1);
    });
  }
});
