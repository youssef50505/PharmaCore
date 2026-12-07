import { test, expect, Page, APIRequestContext } from '@playwright/test';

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
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
    openedShiftId = (await r.json()).id;
  }
  ownerHeaders = owner;
  // Distinct medicines: adding the same one twice just raises its quantity, which grows no new row.
  const meds = await (await request.get('/api/medicines?limit=20', { headers: owner })).json();
  const list = Array.isArray(meds) ? meds : meds.items || [];
  distinctNames = list.map((m: any) => m.name_en).filter(Boolean).slice(0, 10);
  expect(distinctNames.length, 'the demo seed has too few medicines to fill a cart').toBeGreaterThanOrEqual(8);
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

/** The toolbar, the card that holds it, and the column that scrolls - the three boxes the ticket measured. */
const boxes = (page: Page) => page.evaluate(() => {
  // Found by the invoice label itself, not by a test id: the ticket has to fail on the code before the fix with the
  // toolbar's real position, not with "the hook is missing". The label span exists on both versions.
  const label = Array.from(document.querySelectorAll('span'))
    .find((el) => el.children.length === 0 && /أصناف الفاتورة|Invoice items/.test(el.textContent || '')) as HTMLElement | undefined;
  const toolbar = label?.parentElement as HTMLElement | null;
  if (!toolbar) return null;
  const card = toolbar.parentElement as HTMLElement;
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

  for (const vp of VIEWPORTS) {
    test(`the toolbar is fully visible after ${vp.lines} lines at ${vp.width}x${vp.height}`, async ({ page }) => {
      await openPos(page, vp.width, vp.height);
      for (let i = 0; i < vp.lines; i += 1) {
        await addItem(page, distinctNames[i]);
        const m = await boxes(page);
        expect(m, 'the invoice toolbar is not on the page').not.toBeNull();
        expect(m!.toolbarHeight, 'the toolbar lost its height').toBeGreaterThan(20);
        expect(m!.toolbarTop, `line ${i + 1}: the toolbar is above the column's top edge`).toBeGreaterThanOrEqual(m!.columnTop - 1);
        expect(m!.toolbarBottom, `line ${i + 1}: the toolbar is clipped at the bottom`).toBeLessThanOrEqual(m!.columnBottom + 1);
        expect(m!.cardScrollable, 'the card grew its own scrollbar').toBe(false);
      }

      // and it stays pinned when the column itself scrolls, as long as the card is still on screen
      const pinned = await page.evaluate(() => {
        const label = Array.from(document.querySelectorAll('span'))
          .find((el) => el.children.length === 0 && /أصناف الفاتورة|Invoice items/.test(el.textContent || '')) as HTMLElement;
        const toolbar = label.parentElement as HTMLElement;
        const card = toolbar.parentElement as HTMLElement;
        const column = card.parentElement as HTMLElement;
        const cardTopInColumn = Math.round(card.getBoundingClientRect().top - column.getBoundingClientRect().top + column.scrollTop);
        column.scrollTop = cardTopInColumn + 40;
        const t = toolbar.getBoundingClientRect();
        const c = column.getBoundingClientRect();
        return {
          scrollTop: Math.round(column.scrollTop), cardTopInColumn,
          toolbarTop: Math.round(t.top), toolbarBottom: Math.round(t.bottom),
          columnTop: Math.round(c.top), columnBottom: Math.round(c.bottom),
          cardBottom: Math.round(card.getBoundingClientRect().bottom),
        };
      });
      expect(pinned.scrollTop, 'the column never scrolled past the card top').toBeGreaterThan(pinned.cardTopInColumn);
      expect(pinned.cardBottom, 'the card left the screen: nothing to pin against').toBeGreaterThan(pinned.columnTop + 40);
      expect(pinned.toolbarTop, 'the toolbar scrolled away with the column').toBeGreaterThanOrEqual(pinned.columnTop - 1);
      expect(pinned.toolbarBottom, 'the toolbar is clipped at the bottom').toBeLessThanOrEqual(pinned.columnBottom + 1);
    });
  }
});
