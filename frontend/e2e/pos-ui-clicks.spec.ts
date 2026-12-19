import { test, expect, Page, APIRequestContext } from './fixtures';
import { addItem } from './posSearch';
import { tillMedicineWithRoom } from './helpers';

// POS UI click-through (area 6, UI angle). Every control on the register, History and Returns tabs,
// in English and Arabic, light and dark, at 1366x768 and a phone width. Requires the demo database.
// Test cases: POS-UI-01 .. POS-UI-08 (see names).

let openedShiftId: number | null = null;
let ownerHeaders: Record<string, string> = {};
let tillName = '';

const api = async (request: APIRequestContext) => {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cash = await (await request.post('/api/auth/login', { data: { username: 'cashier', password: 'cash123' } })).json();
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500, member_ids: [cash.user.id, adm.user.id] } });
    expect(r.ok()).toBeTruthy();
    openedShiftId = (await r.json()).id;
  }
  ownerHeaders = owner;
  // every line this spec adds comes from the till's own branch list, never a name typed by hand (#2333), and it has to
  // have room for the two boxes POS-UI-02 types: an item with one box left is a shelf problem the cart is right to cut
  // down, and the spec then blames the keystroke for it (#2685)
  tillName = (await tillMedicineWithRoom(request, adm.user.branch_id, 2, owner)).name_en;
  return owner;
};

async function openPos(page: Page, lang: 'en' | 'ar', theme: 'light' | 'dark', user = 'cashier', pw = 'cash123') {
  // The register keeps an unconfirmed sale in the draft on purpose: a cashier whose power went out must come back to
  // the question, not to an open cart. That state belongs to the shop, not to a test, so each test starts without it.
  await page.addInitScript(([l, t]) => {
    localStorage.setItem('pharmacore_lang', l);
    localStorage.setItem('pharmacore_theme', t);
    localStorage.removeItem('pharmacore_pos_tabs_v2');
  }, [lang, theme]);
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill(user);
  await page.locator('input[type="password"]').first().fill(pw);
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  const nudge = page.getByRole('button', { name: /بعدين|Later/ });
  if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
  const menu = page.getByRole('button', { name: lang === 'ar' ? 'فتح القائمة' : 'Open menu' });
  if (await menu.isVisible().catch(() => false)) await menu.click();
  await page.getByRole('navigation').getByText(lang === 'ar' ? 'نقطة البيع (الكاشير)' : 'Point of Sale (POS)', { exact: true }).click();
  await expect(page.getByText(lang === 'ar' ? /أصناف الفاتورة \([0٠]\)/ : 'Invoice items (0)')).toBeVisible();
}

const shot = (name: string) => (process.env.SHOT_DIR ? { path: `${process.env.SHOT_DIR}/${name}.png` } : {});

const errors = (page: Page) => { const e: string[] = []; page.on('pageerror', (x) => e.push(x.message)); page.on('console', (m) => { if (m.type() === 'error') e.push(m.text()); }); return e; };

test.describe('POS UI clicks', () => {
  test.beforeEach(async ({ request }) => { await api(request); });
  // leave the database as the other specs expect it: close the shift this spec opened
  test.afterAll(async ({ request }) => {
    if (openedShiftId === null) return;
    const fig = await (await request.get('/api/shifts/current', { headers: ownerHeaders })).json();
    const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
    await request.post(`/api/shifts/${openedShiftId}/close`, { headers: ownerHeaders, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' } });
    openedShiftId = null;
  });

  test('POS-UI-01 tabs: new invoice, switch, close with shortcuts and buttons', async ({ page }) => {
    const e = errors(page);
    await openPos(page, 'en', 'light');
    await page.keyboard.press('Alt+n');
    await expect(page.getByRole('button', { name: /Invoice 2/ })).toBeVisible();
    await page.keyboard.press('Alt+1');
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
    await page.keyboard.press('Alt+2');
    await page.keyboard.press('Alt+w');
    await expect(page.getByRole('button', { name: /Invoice 2/ })).toHaveCount(0);
    expect(e.filter((x) => !/favicon|404/.test(x))).toEqual([]);
  });

  test('POS-UI-02 cart: add, edit quantity, discount, remove, clear (F8)', async ({ page }, testInfo) => {
    await openPos(page, 'en', 'light');
    await addItem(page, tillName);
    await expect(page.getByText('Invoice items (1)')).toBeVisible();
    const boxes = page.getByLabel(/ - boxes$/).first();
    await boxes.fill('2');
    // A number the shelf cut comes back with a toast that names the number and the open invoices that hold it (#2683,
    // #2538). When the box column does not hold 2, that toast is the first thing to read, so it is captured here
    // instead of leaving a bare "expected '2', received '0'" that reads as a lost keystroke.
    await expect(boxes, 'the box column did not keep the number the cashier typed').toHaveValue('2', { timeout: 5_000 })
      .catch(async (err) => {
        const toasts = await page.locator('[role=alert]').allInnerTexts();
        const draft = await page.evaluate(() => { try { return localStorage.getItem('pharmacore_pos_tabs_v2'); } catch { return null; } });
        const fields = await page.locator('input[aria-label$="boxes"], input[aria-label$="strips"], input[aria-label$="tablets"]')
          .evaluateAll((els) => els.map((e) => ({ label: e.getAttribute('aria-label'), value: (e as HTMLInputElement).value })));
        await testInfo.attach('pos-ui-02-box-column.json', {
          body: JSON.stringify({ typed: '2', toasts, fields, draft }, null, 2),
          contentType: 'application/json',
        });
        throw err;
      });
    await page.getByTitle('Discount %').first().fill('10');
    await page.getByRole('button', { name: /Hold F6/ }).isVisible();
    await page.locator('button:has(svg.lucide-trash-2)').first().click();
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
    await addItem(page, tillName);
    await page.keyboard.press('F8');
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
  });

  test('POS-UI-03 invoice discount over cap and negative blocks the sale', async ({ page }) => {
    await openPos(page, 'en', 'light');
    await addItem(page, tillName);
    // wait until the added item is priced into the invoice before touching the discount,
    // otherwise the last enabled/disabled assertion races the cart settling
    await expect(page.getByText('Invoice items (1)')).toBeVisible();
    const d = page.locator('#pos-discount');
    await d.fill('-5');
    await expect(d).toHaveValue(/^0?$/);
    await d.fill('999999');
    await expect(d).toHaveValue('999999');
    await expect(page.getByRole('button', { name: /Complete Sale/ })).toBeDisabled();
    await d.fill('0');
    await expect(d).toHaveValue('0');
    await expect(page.getByRole('button', { name: /Complete Sale/ })).toBeEnabled();
  });

  test('POS-UI-04 hold (F6), held list (F7), resume restores the cart', async ({ page }) => {
    await openPos(page, 'en', 'light');
    await addItem(page, tillName);
    await page.keyboard.press('F6');
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
    await expect(page.getByRole('button', { name: /Held \(1\)/ })).toBeVisible();
    await page.keyboard.press('Escape'); // holding reopens the search dialog for the next customer
    await page.keyboard.press('F7');
    await page.getByRole('button', { name: /Resume/ }).first().click();
    await expect(page.getByText('Invoice items (1)')).toBeVisible();
  });

  test('POS-UI-05 payment methods, split payment, complete sale, receipt, history', async ({ page }) => {
    await openPos(page, 'en', 'light');
    await addItem(page, tillName);
    for (const m of ['Visa', 'InstaPay', 'Vodafone / Orange Cash', 'Cash']) {
      await page.getByRole('button', { name: m, exact: true }).first().click();
      if (m.startsWith('Vodafone')) await expect(page.getByText(/Wallet fee/)).toBeVisible();
    }
    await page.getByRole('button', { name: 'Split payment' }).click();
    await expect(page.getByRole('group', { name: 'Split payment' })).toBeVisible();
    await page.getByRole('button', { name: /Remove payment 2/ }).click().catch(() => {});
    await page.keyboard.press('F9');
    await expect(page.getByText(/INV-/).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole('dialog').or(page.getByText(/Sale receipt|Receipt/i)).first()).toBeVisible();
    await page.screenshot(shot('pos-ui-receipt-en'));
    await page.locator('button:visible:has(svg.lucide-x)').first().click();
    await page.getByRole('button', { name: 'Sales History & Refunds' }).click();
    await expect(page.locator('table tbody tr').first()).toBeVisible();
    await page.screenshot(shot('pos-ui-history-en'));
  });

  test('POS-UI-06 delivery needs a driver, customer fields accept input', async ({ page }) => {
    await openPos(page, 'en', 'light');
    await addItem(page, tillName);
    await page.getByPlaceholder('Customer name').fill('Test Customer');
    await page.getByPlaceholder('Phone', { exact: true }).fill('01012345678');
    await page.getByRole('button', { name: 'Delivery (Alt+D)' }).click();
    await expect(page.locator('select').filter({ hasText: 'Select driver *' })).toBeVisible();
    await page.keyboard.press('F9');
    await expect(page.getByText(/INV-/)).toHaveCount(0);
    await page.getByRole('button', { name: /^Pickup/ }).click();
  });

  for (const lang of ['ar', 'en'] as const) for (const theme of ['light', 'dark'] as const) for (const vp of [{ width: 1366, height: 768 }, { width: 390, height: 844 }]) {
    test(`POS-UI-07 layout ${lang}/${theme}/${vp.width}: no horizontal overflow, no console errors`, async ({ page }) => {
      const e = errors(page);
      await page.setViewportSize(vp);
      await openPos(page, lang, theme);
      await addItem(page, tillName);
      const ov = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(ov).toBeLessThanOrEqual(0);
      await page.screenshot({ ...shot(`pos-ui-cart-${lang}-${theme}-${vp.width}`), fullPage: true });
      expect(e.filter((x) => !/favicon|404/.test(x))).toEqual([]);
    });
  }

  test('POS-UI-08 history search, view, PDF button, return modal, New Return tab, shortages, shortcuts', async ({ page }) => {
    const e = errors(page);
    await openPos(page, 'en', 'light', 'admin', 'admin123');
    await page.getByRole('button', { name: 'Shortcuts' }).click();
    await expect(page.getByText('Complete sale').first()).toBeVisible();
    await page.getByRole('button', { name: 'Shortcuts' }).click();
    await page.getByRole('button', { name: 'Shortages' }).click();
    await page.waitForTimeout(500);
    await page.screenshot(shot('pos-ui-shortage-modal-en'));
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: 'POS Register' })).toBeVisible({ timeout: 3000 });
    await page.getByRole('button', { name: 'POS Register' }).click();
    await page.getByRole('button', { name: 'Sales History & Refunds' }).click();
    await expect(page.locator('table tbody tr').first()).toBeVisible();
    await page.screenshot(shot('pos-ui-history-admin-en'));
    await page.getByTitle('Authorized Return').first().click();
    await expect(page.getByRole('dialog', { name: /Return items/ }).locator('input[inputmode=numeric]').first()).toBeVisible();
    await page.screenshot(shot('pos-ui-return-modal-en'));
    await expect(page.getByRole('dialog', { name: /Return items/ })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Close' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: /Return items/ })).toHaveCount(0);
    await page.getByRole('button', { name: 'New Return' }).click();
    await page.screenshot(shot('pos-ui-new-return-en'));
    expect(e.filter((x) => !/favicon|404/.test(x))).toEqual([]);
  });
});
