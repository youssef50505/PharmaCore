import { test, expect, Page, APIRequestContext } from '@playwright/test';
import { cashierMedicines } from './helpers';

const SHOT = process.env.SHOT_DIR;

/** Real invoices through the real API, so the history has something to scroll: no mock, the same rows a till has. */
let tillName = '';

async function seedSales(request: APIRequestContext, count: number) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const h = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: h })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: h, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
  }
  // the till's own list for this branch: a catalogue medicine the till never shows cannot be sold from it (#2333)
  const meds = await cashierMedicines<any>(request, adm.user.branch_id, h);
  const list = meds.filter((m: any) => Number(m.selling_price) > 0 && !m.controlled_class);
  expect(list.length).toBeGreaterThan(0);
  tillName = list[0].name_en;
  for (let i = 0; i < count; i += 1) {
    const r = await request.post('/api/sales', { headers: h, data: {
      branch_id: adm.user.branch_id, payment_method: 'cash', amount_paid: 100000,
      items: [{ medicine_id: list[i % list.length].id, quantity: 1 }] } });
    expect(r.ok(), `seeding invoice ${i + 1}: ${await r.text()}`).toBeTruthy();
  }
}

// #1851 / #1852: the toast stack must never sit on the tender bar - the change due is the figure the cashier reads
// while handing money back - and one refusal must be reported once, not twice.
// #1869: the invoice history must bound its table and scroll, or the print/PDF/return buttons of every row below the
// fold are unreachable.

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

async function addItem(page: Page, q: string) {
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill(q);
  const first = page.locator('div.divide-y > div > button.flex-1').first();
  await expect(first).toBeVisible();
  await first.click();
  await page.keyboard.press('Escape');
}

// Every test starts with a shift and one name the till can actually search: a name typed by hand only lands on the
// demo seed, and a spec that keeps one goes red the day the seed changes (#2333).
test.beforeEach(async ({ request }) => {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const h = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: h })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: h, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
  }
  const meds = await cashierMedicines<any>(request, adm.user.branch_id, h);
  const list = meds.filter((m: any) => Number(m.selling_price) > 0 && !m.controlled_class);
  expect(list.length, 'الصيدلية ملهاش أدوية في الـseed').toBeGreaterThan(0);
  tillName = list[0].name_en;
});

test('POS-TOAST-01 a refusal leaves the tender bar readable and is said once', async ({ page }) => {
  await openPos(page, 1024, 768);
  await addItem(page, tillName);
  // the customer hands over 500, so the change is a real figure the cashier reads
  const paid = page.locator('#pos-amount-paid');
  if (await paid.isVisible().catch(() => false)) await paid.fill('500');
  // a box holds 2 strips: asking for 3 is refused, and the refusal is exactly when the change must stay visible
  const strips = page.getByLabel(/ - الشرائط$/).first();
  await strips.fill('3');
  const toast = page.locator('[data-toast-layer="corner"]');
  await expect(toast).toBeVisible();

  const rects = await page.evaluate(() => {
    const stack = document.querySelector('[data-toast-layer="corner"]') as HTMLElement;
    const bar = document.querySelector('div.sticky.bottom-0.z-20') as HTMLElement;
    const s = stack.getBoundingClientRect();
    const b = bar.getBoundingClientRect();
    const barText = bar.innerText;
    return { stack: { left: s.left, top: s.top, right: s.right, bottom: s.bottom }, bar: { top: b.top, bottom: b.bottom }, barText };
  });
  // the stack clears the bar entirely: nothing of the tender row can be under a toast
  expect(rects.stack.bottom, 'the toast stack covers the tender bar').toBeLessThanOrEqual(rects.bar.top + 1);

  // one refusal, one sentence: the same message twice reads as two problems
  const same = await page.evaluate((msg) => {
    const nodes = Array.from(document.querySelectorAll('[data-toast-layer="corner"] > *'));
    return nodes.filter((n) => (n.textContent || '').includes(msg)).length;
  }, 'الأشرطة لا تزيد');
  expect(same, 'the same refusal was toasted more than once').toBe(1);
  console.log('RECTS', JSON.stringify(rects));
  if (SHOT) await page.screenshot({ path: `${SHOT}/tender-bar-toast.png` });
});

test('POS-TOAST-02 the invoice history scrolls so every row action is reachable', async ({ page, request }) => {
  await seedSales(request, 40);
  await openPos(page, 1024, 768);
  await page.getByText(/سجل الفواتير والمرتجعات/).first().click();
  const table = page.locator('table.w-full.text-sm', { hasText: 'INV-' }).first();
  await expect(table).toBeVisible({ timeout: 15_000 });

  const box = await page.evaluate(() => {
    const t = (Array.from(document.querySelectorAll('table.w-full.text-sm')).find((x) => /INV-/.test(x.textContent || '')) || document.querySelector('table.w-full.text-sm')) as HTMLElement;
    const wrapper = t.parentElement as HTMLElement;
    const card = wrapper.parentElement as HTMLElement;
    return {
      rows: t.querySelectorAll('tbody tr').length,
      wrapperClient: wrapper.clientHeight, wrapperScroll: wrapper.scrollHeight,
      wrapperOverflowY: getComputedStyle(wrapper).overflowY,
      cardClient: card.clientHeight, cardScroll: card.scrollHeight,
    };
  });
  expect(box.rows, 'the history is too short to prove anything').toBeGreaterThan(8);
  // the wrapper is the box that scrolls, and it is bounded by the card instead of growing with the table
  expect(box.wrapperScroll).toBeGreaterThan(box.wrapperClient);
  expect(['auto', 'scroll']).toContain(box.wrapperOverflowY);
  expect(box.cardScroll, 'the card must not grow past its own box').toBeLessThanOrEqual(box.cardClient);

  // the last row's action is reachable by scrolling that box, not merely present in the DOM
  const reachable = await page.evaluate(() => {
    const t = (Array.from(document.querySelectorAll('table.w-full.text-sm')).find((x) => /INV-/.test(x.textContent || '')) || document.querySelector('table.w-full.text-sm')) as HTMLElement;
    const wrapper = t.parentElement as HTMLElement;
    wrapper.scrollTop = wrapper.scrollHeight;
    const rows = Array.from(t.querySelectorAll('tbody tr'));
    const last = rows[rows.length - 1] as HTMLElement;
    const btn = last.querySelector('button') as HTMLElement | null;
    if (!btn) return null;
    const r = btn.getBoundingClientRect();
    const w = wrapper.getBoundingClientRect();
    return { inside: r.top >= w.top - 1 && r.bottom <= w.bottom + 1, top: Math.round(r.top), wrapperTop: Math.round(w.top), wrapperBottom: Math.round(w.bottom) };
  });
  expect(reachable, 'the last row has no action button').not.toBeNull();
  if (SHOT) await page.screenshot({ path: `${SHOT}/history-last-row.png` });
  expect(reachable!.inside, `the last row's button sits outside the scrolling box (${JSON.stringify(reachable)})`).toBe(true);
});
