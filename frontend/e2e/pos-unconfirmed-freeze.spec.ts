import { test, expect, Page, APIRequestContext } from './fixtures';
import { addItem } from './posSearch';
import { cashierMedicineNamesOrFail } from './helpers';

// The frozen cart, measured in the engine we ship. jsdom proves the attribute is on the element; it does not prove
// the browser refuses input, and the whole point of the freeze is that a cashier's keyboard and mouse cannot change a
// basket that may already be an invoice. Chromium is that engine (Electron 45 runs it), so this spec types, clicks and
// presses keys the way a cashier does and checks that nothing moves and nothing else leaves the till.
// Test case: POS-CONN-03.

let ownerHeaders: Record<string, string> = {};
let tillMedicine = '';

async function prepare(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  ownerHeaders = { Authorization: `Bearer ${adm.access_token}` };
  tillMedicine = (await cashierMedicineNamesOrFail(request, adm.user.branch_id, ownerHeaders))[0];
  const cur = await (await request.get('/api/shifts/current', { headers: ownerHeaders })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: ownerHeaders, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
  }
}

async function salesCount(request: APIRequestContext): Promise<number> {
  const r = await request.get('/api/sales?limit=1', { headers: ownerHeaders });
  expect(r.ok()).toBeTruthy();
  return Number(r.headers()['x-total-count'] ?? -1);
}

async function openPosWithOneItem(page: Page) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  const nudge = page.getByRole('button', { name: /Later|بعدين/ });
  if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
  await page.getByRole('navigation').getByText('Point of Sale (POS)', { exact: true }).click();
  await expect(page.getByText('Invoice items (0)')).toBeVisible();
  await addItem(page, tillMedicine);
  await expect(page.getByText('Invoice items (1)')).toBeVisible();
  await expect(page.getByRole('button', { name: /complete sale/i })).toBeEnabled();
}

test.describe('POS unconfirmed sale freezes the cart', () => {
  test.beforeEach(async ({ request }) => { await prepare(request); });

  test('POS-CONN-03 the cart takes no input and nothing else is sent until the question is answered', async ({ page, request }) => {
    const before = await salesCount(request);
    await openPosWithOneItem(page);
    let posts = 0;
    await page.route('**/api/sales', async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      posts += 1;
      if (posts > 1) return route.continue(); // the answer to the question is allowed through
      await route.fetch();               // the server books the sale ...
      await route.abort('connectionreset'); // ... and the answer never comes back
    });

    await page.keyboard.press('F9');
    await expect.poll(() => posts).toBe(1);
    await expect(page.getByTestId('pos-unconfirmed-sale')).toBeVisible();
    expect(await salesCount(request)).toBe(before + 1); // the sale really is on the server

    const qty = page.getByLabel(/ - boxes$/).first();
    const before5 = await qty.inputValue();

    // a click on the quantity does not reach it (inert elements are not hit-testable) ...
    await expect(qty.click({ timeout: 2000 })).rejects.toThrow();
    // ... focus is refused by the engine itself, not by our code ...
    await qty.focus();
    expect(await page.evaluate(() => document.activeElement?.tagName ?? '')).not.toBe('INPUT');
    // ... and typing goes nowhere: the controlled value is what it was
    await page.keyboard.type('7');
    await expect(qty).toHaveValue(before5);

    // the send button is not clickable either, and the keyboard shortcut is held
    await expect(page.getByRole('button', { name: /complete sale/i }).click({ timeout: 2000 })).rejects.toThrow();
    await page.keyboard.press('F9');
    await page.keyboard.press('F6'); // hold would park the cart and hide it
    await page.waitForTimeout(500);
    expect(posts).toBe(1);
    expect(await salesCount(request)).toBe(before + 1);

    // the question is answerable: "it did not" re-sends the same request under the same key and finishes the sale
    await page.getByTestId('unconfirmed-not-recorded').click();
    await expect(page.getByText(/INV-/).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId('pos-unconfirmed-sale')).toHaveCount(0);
    expect(await salesCount(request)).toBe(before + 1);
  });
});
