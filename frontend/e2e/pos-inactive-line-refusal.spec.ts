import { test, expect, Page, APIRequestContext } from '@playwright/test';

// #1471: a medicine stopped while it sits in the cart is refused at F9. The refusal has to name the item and say the
// way out - take it off the invoice, or put it back on sale - and the cashier has to be able to read the whole
// sentence at a 1024x768 counter screen. So this measures the message box itself: its own height against its line
// height (the whole sentence is drawn, not one clipped line), clientHeight against scrollHeight and clientWidth
// against scrollWidth (nothing cut inside it), and its box inside the viewport.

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

async function addItem(page: Page, q: string) {
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill(q);
  const first = page.locator('div.divide-y > div > button.flex-1').first();
  await expect(first).toBeVisible();
  await first.click();
  await page.keyboard.press('Escape');
}

test.describe('a stopped line is refused in full on the till (#1471)', () => {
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

  test('at 1024x768 the refusal shows the item and the way out, and nothing of it is clipped', async ({ page, request }) => {
    const meds = await (await request.get('/api/medicines?limit=5', { headers: ownerHeaders })).json();
    const list = Array.isArray(meds) ? meds : meds.items || [];
    const med = list.find((m: any) => m.stock > 0 || m.available_tablets > 0) || list[0];
    expect(med, 'the seed has no medicine to put on the invoice').toBeTruthy();

    await openPos(page, 1024, 768);
    await addItem(page, med.name_en);

    // the pharmacist stops the item at the catalogue while the line is on the invoice
    const off = await request.delete(`/api/medicines/${med.id}`, { headers: ownerHeaders });
    expect(off.ok(), await off.text()).toBeTruthy();

    try {
      await page.keyboard.press('F9');
      const toast = page.getByRole('alert').filter({ hasText: 'شيله من الفاتورة' }).first();
      await expect(toast).toBeVisible({ timeout: 15_000 });

      const m = await toast.evaluate((el) => {
        const r = el.getBoundingClientRect();
        const cs = getComputedStyle(el);
        const lineHeight = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.4;
        return {
          top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right),
          height: Math.round(r.height), lineHeight: Math.round(lineHeight),
          clientHeight: el.clientHeight, scrollHeight: el.scrollHeight,
          clientWidth: el.clientWidth, scrollWidth: el.scrollWidth,
          text: el.textContent || '',
        };
      });

      // the sentence is there, names the item, and carries both ways out
      expect(m.text).toContain(med.name_en);
      expect(m.text).toContain('شيله من الفاتورة');
      expect(m.text).toContain('رجّعه للبيع');

      // the whole sentence is drawn: at least two lines of its own text, never one clipped line
      expect(m.height, `the message is ${m.height}px tall, a single ${m.lineHeight}px line`).toBeGreaterThan(m.lineHeight * 1.8);
      // and nothing is cut inside the box
      expect(m.scrollHeight, 'the message is clipped vertically').toBeLessThanOrEqual(m.clientHeight + 1);
      expect(m.scrollWidth, 'the message is clipped horizontally').toBeLessThanOrEqual(m.clientWidth + 1);
      // and it sits inside the counter screen
      expect(m.top).toBeGreaterThanOrEqual(0);
      expect(m.bottom, 'the message runs off the bottom of the screen').toBeLessThanOrEqual(768);
      expect(m.left).toBeGreaterThanOrEqual(0);
      expect(m.right).toBeLessThanOrEqual(1024);
    } finally {
      // the catalogue is shared: put the item back on sale for the specs that follow
      await request.put(`/api/medicines/${med.id}`, { headers: ownerHeaders, data: { is_active: true } });
    }
  });
});
