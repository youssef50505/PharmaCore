import { test, expect, Page, APIRequestContext } from './fixtures';
import { addItem } from './posSearch';
import { cashierMedicineNamesOrFail } from './helpers';

// POS sale in progress when the connection or the database goes away (PostgreSQL restart, engine restart, a LAN
// blip). The real page, the real Idempotency-Key middleware, the real database. The cashier keeps the cart, sees an
// error instead of a receipt, and taps Complete Sale again: ONE invoice, stock down once, whatever happened to the
// first attempt. Test cases: POS-CONN-01 (answer lost after the sale committed), POS-CONN-02 (database unavailable, 503).

let ownerHeaders: Record<string, string> = {};
let tillMedicine = '';
let openedShiftId: number | null = null;

async function prepare(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  ownerHeaders = { Authorization: `Bearer ${adm.access_token}` };
  // the medicine comes from the till's own branch list: a name typed by hand only lands on the demo seed (#2333)
  tillMedicine = (await cashierMedicineNamesOrFail(request, adm.user.branch_id, ownerHeaders))[0];
  const cur = await (await request.get('/api/shifts/current', { headers: ownerHeaders })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: ownerHeaders, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
    openedShiftId = (await r.json()).id;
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
  // The till puts the line on screen before the server has priced it, and F9 refuses a line with no price yet
  // (priceUpdating). Press F9 in that window and nothing is posted: the cashier is told the prices are still
  // being confirmed. Wait for the state the till itself waits for - the Complete Sale button is disabled while a
  // quote is in flight - so the keypress lands on a priced cart.
  await expect(page.getByRole('button', { name: /complete sale/i })).toBeEnabled();
}

test.describe('POS sale and a lost connection', () => {
  test.beforeEach(async ({ request }) => { await prepare(request); });
  test.afterAll(async ({ request }) => {
    if (openedShiftId === null) return;
    const fig = await (await request.get('/api/shifts/current', { headers: ownerHeaders })).json();
    const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
    await request.post(`/api/shifts/${openedShiftId}/close`, { headers: ownerHeaders, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' } });
    openedShiftId = null;
  });

  test('POS-CONN-01 the sale committed but its answer was lost: retry gives one invoice, not two', async ({ page, request }) => {
    const before = await salesCount(request);
    await openPosWithOneItem(page);
    const keys: string[] = [];
    let attempt = 0;
    await page.route('**/api/sales', async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      keys.push(route.request().headers()['idempotency-key'] || '');
      attempt += 1;
      if (attempt === 1) {
        await route.fetch(); // the server books the sale ...
        await route.abort('connectionreset'); // ... and the cashier never hears about it
        return;
      }
      await route.continue();
    });
    await page.keyboard.press('F9');
    await expect.poll(() => attempt).toBe(1);
    await expect(page.getByRole('button', { name: /complete sale/i })).toBeEnabled(); // the failed attempt is over
    await expect(page.getByText(/INV-/)).toHaveCount(0);
    await expect(page.getByText('Invoice items (1)')).toBeVisible(); // cart kept
    expect(await salesCount(request)).toBe(before + 1); // it really was booked
    // The answer never arrived, so the till does not hand the cart back as if nothing happened: it asks whether the
    // sale went through, and only that answer sends anything again (#2026-12-12, owner decision).
    await expect(page.getByTestId('pos-unconfirmed-sale')).toBeVisible();
    await page.getByTestId('unconfirmed-not-recorded').click(); // the cashier checked and did not find it
    await expect(page.getByText(/INV-/).first()).toBeVisible({ timeout: 15_000 });
    expect(keys.length).toBe(2);
    expect(keys[0]).not.toBe('');
    expect(keys[1]).toBe(keys[0]); // same key, so the server replays instead of selling twice
    expect(await salesCount(request)).toBe(before + 1);
  });

  test('POS-CONN-02 database unavailable (503): cart kept, nothing booked, retry sells once', async ({ page, request }) => {
    const before = await salesCount(request);
    await openPosWithOneItem(page);
    let attempt = 0;
    await page.route('**/api/sales', async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      attempt += 1;
      if (attempt === 1) {
        await route.fulfill({
          status: 503, contentType: 'application/json', headers: { 'Retry-After': '5' },
          body: JSON.stringify({ code: 'database_unavailable', detail: 'Database temporarily unavailable', request_id: 'e2e' }),
        });
        return;
      }
      await route.continue();
    });
    await page.keyboard.press('F9');
    await expect.poll(() => attempt).toBe(1);
    await expect(page.getByRole('button', { name: /complete sale/i })).toBeEnabled(); // the failed attempt is over
    await expect(page.getByText(/INV-/)).toHaveCount(0);
    await expect(page.getByText('Invoice items (1)')).toBeVisible();
    expect(await salesCount(request)).toBe(before);
    // a 5xx is an unknown outcome too: the server may have committed before it answered. The cart is frozen and the
    // cashier answers the question - "it did not" re-sends the same request under the same key.
    await expect(page.getByTestId('pos-unconfirmed-sale')).toBeVisible();
    await page.getByTestId('unconfirmed-not-recorded').click();
    await expect(page.getByText(/INV-/).first()).toBeVisible({ timeout: 15_000 });
    expect(await salesCount(request)).toBe(before + 1);
  });
});
