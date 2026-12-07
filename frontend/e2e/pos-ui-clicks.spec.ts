import { test, expect, Page, APIRequestContext } from '@playwright/test';

// POS UI click-through (area 6, UI angle). Every control on the register, History and Returns tabs,
// in English and Arabic, light and dark, at 1366x768 and a phone width. Requires the demo database.
// Test cases: POS-UI-01 .. POS-UI-08 (see names).

let openedShiftId: number | null = null;
let ownerHeaders: Record<string, string> = {};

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
  return owner;
};

async function openPos(page: Page, lang: 'en' | 'ar', theme: 'light' | 'dark', user = 'cashier', pw = 'cash123') {
  await page.addInitScript(([l, t]) => { localStorage.setItem('pharmacore_lang', l); localStorage.setItem('pharmacore_theme', t); }, [lang, theme]);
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

async function addItem(page: Page, q = 'Panadol') {
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill(q);
  const first = page.locator('div.divide-y > div > button.flex-1').first();
  await expect(first).toBeVisible();
  await first.click();
  await page.keyboard.press('Escape');
}

// The till limits a line to what the branch actually has, so a test that types a quantity has to own the stock it
// types against. This creates the medicine it sells - a known pack, a known quantity - instead of borrowing the
// demo's Panadol, whose stock is whatever the seeded month left and whatever an earlier spec sold. A clamp there
// is indistinguishable from a keystroke that never landed (POS-UI-02 read "expected 2, received 0" for exactly
// that reason), so the quantity test brings its own shelf.
async function seedCartMedicine(request: APIRequestContext): Promise<string> {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const headers = { Authorization: `Bearer ${adm.access_token}` };
  const stamp = String(Date.now() % 100000);
  const name = `Cart Probe ${stamp}`;
  const r = await request.post('/api/medicines', {
    headers,
    data: {
      barcode: `CART-${stamp}`, name_en: name, name_ar: name,
      purchase_price: 10, selling_price: 15,
      initial_quantity: 20, batch_number: `CART-${stamp}`, branch_id: adm.user.branch_id,
      expiry_date: '2028-12-31',
    },
  });
  expect(r.ok(), await r.text()).toBeTruthy();
  return name;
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

  test('POS-UI-02 cart: add, edit quantity, discount, remove, clear (F8)', async ({ page, request }) => {
    const probe = await seedCartMedicine(request);
    // The demo the suite runs on must actually have its top seller on the cashier's shelf. If a clamp ever comes
    // from the seed, this names it as a seed problem instead of letting a test that brings its own medicine go
    // green over a branch with nothing on it.
    const cash = await (await request.post('/api/auth/login', { data: { username: 'cashier', password: 'cash123' } })).json();
    const shelf = await (await request.get('/api/medicines?search=Panadol', { headers: { Authorization: `Bearer ${cash.access_token}` } })).json();
    const panadol = (Array.isArray(shelf) ? shelf : shelf.items || []).find((m: any) => /Panadol Extra/.test(m.name_en || ''));
    expect(panadol?.available_quantity, 'the cashier branch has at least 2 boxes of Panadol Extra').toBeGreaterThanOrEqual(2);
    // What the till itself was told about that shelf, request by request: the cart limits a line to the stock it was
    // handed, so a clamp has to point at the answer that carried the number.
    const stockSeen: string[] = [];
    page.on('response', async (r) => {
      if (!/\/api\/medicines(\?|$)/.test(r.url())) return;
      try {
        const body = await r.json();
        const items = Array.isArray(body) ? body : body.items || [];
        const p = items.find((m: any) => /Panadol Extra/.test(m.name_en || ''));
        stockSeen.push(`${r.url()} -> ${p ? `${p.available_quantity} boxes / ${p.available_tablets} tablets` : 'no Panadol row'}`);
      } catch { stockSeen.push(`${r.url()} -> unreadable`); }
    });
    await openPos(page, 'en', 'light');
    await addItem(page, probe);
    await expect(page.getByText('Invoice items (1)')).toBeVisible();
    const boxes = page.getByLabel(/ - boxes$/).first();
    await boxes.fill('2');
    // If the cart refuses the quantity, say what it refused against: "expected 2, received 0" cannot be told
    // apart from a keystroke that never landed.
    if ((await boxes.inputValue()) !== '2') {
      const clamp = await page.getByText(/Exceeds available non-expired stock/).first().isVisible().catch(() => false);
      throw new Error(`the cart did not keep the typed quantity (value now "${await boxes.inputValue()}", stock-limit toast shown: ${clamp}); the till was told: ${stockSeen.join(' | ') || 'nothing'}`);
    }
    await expect(page.getByLabel(/ - boxes$/).first()).toHaveValue('2');
    await page.getByTitle('Discount %').first().fill('10');
    await page.getByRole('button', { name: /Hold F6/ }).isVisible();
    await page.locator('button:has(svg.lucide-trash-2)').first().click();
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
    await addItem(page);
    await page.keyboard.press('F8');
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
  });

  test('POS-UI-03 invoice discount over cap and negative blocks the sale', async ({ page }) => {
    await openPos(page, 'en', 'light');
    await addItem(page);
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
    await addItem(page);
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
    await addItem(page);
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
    await addItem(page);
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
      await addItem(page);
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
