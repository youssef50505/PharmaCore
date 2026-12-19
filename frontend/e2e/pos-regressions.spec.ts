import { test, expect } from './fixtures';
import type { Page, APIRequestContext } from './fixtures';
import { cashierMedicineNamesOrFail } from './helpers';

// Cashier-path regressions found by hand on the running till (QC counter lane).
// Each test fails if the behaviour it protects ever stops; no swallowed catches, no visibility branches.
// Demo database required (playwright.config.ts boots it with PHARMACORE_DEMO_DATA=1).

type Api = { owner: HeadersInit; cashier: HeadersInit; branchId: number };

async function api(request: APIRequestContext): Promise<Api> {
  const adm = await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  expect(adm.ok(), 'admin login').toBeTruthy();
  const admBody = await adm.json();
  const cash = await request.post('/api/auth/login', { data: { username: 'cashier', password: 'cash123' } });
  expect(cash.ok(), 'cashier login').toBeTruthy();
  const cashBody = await cash.json();
  const owner = { Authorization: `Bearer ${admBody.access_token}` };
  const cashier = { Authorization: `Bearer ${cashBody.access_token}` };

  const current = await request.get('/api/shifts/current', { headers: owner });
  expect(current.ok(), 'shifts/current').toBeTruthy();
  const currentBody = await current.json();
  if (!currentBody.shift) {
    const opened = await request.post('/api/shifts/open', {
      headers: owner,
      data: { branch_id: admBody.user.branch_id, opening_cash: 500, member_ids: [cashBody.user.id, admBody.user.id] },
    });
    expect(opened.ok(), 'shift open: ' + (await opened.text())).toBeTruthy();
  }
  const after = await (await request.get('/api/shifts/current', { headers: owner })).json();
  expect(after.shift, 'a shift is open for the till').toBeTruthy();
  return { owner, cashier, branchId: admBody.user.branch_id };
}

async function salesCount(request: APIRequestContext, headers: HeadersInit): Promise<number> {
  // The list is a page; the count is the header. Counting rows capped this at the page size, so once the demo data
  // held 100 invoices the count never moved again and "before + 1" could never be true (#2333, same family).
  const r = await request.get('/api/sales?limit=1', { headers });
  expect(r.ok(), 'sales list').toBeTruthy();
  const total = r.headers()['x-total-count'];
  if (total !== undefined) return Number(total);
  const body = await r.json();
  const rows = Array.isArray(body) ? body : body.items || body.sales || [];
  return rows.length;
}

async function openTill(page: Page) {
  await page.addInitScript(() => {
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_theme', 'light');
  });
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('cashier');
  await page.locator('input[type="password"]').first().fill('cash123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('navigation').getByText('نقطة البيع (الكاشير)', { exact: true }).click();
  await expect(page.getByText(/أصناف الفاتورة/).first()).toBeVisible({ timeout: 20_000 });
}

/** Add the first result for a name from the till's own list, and wait until the server has priced the line. */
async function addFirstMedicine(page: Page, term: string) {
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill(term);
  const first = page.locator('div.divide-y > div > button.flex-1').first();
  await expect(first).toBeVisible({ timeout: 10_000 });
  await first.click();
  await page.keyboard.press('Escape');
  // the paid field's placeholder is the amount due, and it only fills once the line is priced
  await expect(page.locator('#pos-amount-paid')).toHaveAttribute('placeholder', /\d/, { timeout: 15_000 });
}

test('a double F9 bills the customer once', async ({ page, request }) => {
  const { owner, branchId } = await api(request);
  const [tillName] = await cashierMedicineNamesOrFail(request, branchId, owner);
  const before = await salesCount(request, owner);
  const posted: number[] = [];
  page.on('response', (r) => {
    if (r.url().includes('/api/sales') && r.request().method() === 'POST') posted.push(r.status());
  });

  await openTill(page);
  await addFirstMedicine(page, tillName);
  await page.keyboard.press('F9');
  await page.keyboard.press('F9');

  await expect(page.getByRole('dialog', { name: /إيصال البيع/ })).toBeVisible({ timeout: 20_000 });
  expect(posted.filter((s) => s === 200)).toHaveLength(1);
  expect(await salesCount(request, owner)).toBe(before + 1);
});

test('a lost response at F9 and a retry still bill once', async ({ page, request }) => {
  const { owner, branchId } = await api(request);
  const [tillName] = await cashierMedicineNamesOrFail(request, branchId, owner);
  const before = await salesCount(request, owner);
  let dropped = false;
  await page.route('**/api/sales', async (route) => {
    if (route.request().method() !== 'POST' || dropped) {
      await route.continue();
      return;
    }
    dropped = true;
    await route.fetch(); // the server commits the sale
    await route.fulfill({ status: 502, contentType: 'application/json', body: '{"detail":"gateway timeout"}' });
  });

  await openTill(page);
  await addFirstMedicine(page, tillName);
  await page.keyboard.press('F9');
  // the till saw a failure but the sale is on the server
  await expect.poll(async () => salesCount(request, owner), { timeout: 20_000 }).toBe(before + 1);

  // the retry does not bill again: the till keeps the cart and asks the question first, because an answer that never
  // came means the sale may already be on the server
  await page.keyboard.press('F9');
  await expect(page.getByTestId('pos-unconfirmed-sale')).toBeVisible({ timeout: 20_000 });
  expect(await salesCount(request, owner)).toBe(before + 1);

  // "it did not" re-sends the same request under the same key: the server replays its own answer, one invoice
  await page.getByTestId('unconfirmed-not-recorded').click();
  await expect(page.getByRole('dialog', { name: /إيصال البيع/ })).toBeVisible({ timeout: 20_000 });
  expect(await salesCount(request, owner)).toBe(before + 1);
});

test('a cashier cannot discount past the 10% cap, at the till or at the server', async ({ page, request }) => {
  const { owner, cashier, branchId } = await api(request);
  const before = await salesCount(request, owner);
  const [tillName] = await cashierMedicineNamesOrFail(request, branchId, owner);

  await openTill(page);
  await addFirstMedicine(page, tillName);
  const due = Number(await page.locator('#pos-amount-paid').getAttribute('placeholder'));
  expect(due).toBeGreaterThan(0);

  await page.locator('#pos-discount').fill((Math.round(due * 15) / 100).toFixed(2)); // 15%: over the cap, under the bill
  await expect(page.getByText(/أعلى من المسموح/)).toBeVisible();
  const complete = page.getByRole('button', { name: /إتمام البيع/ });
  await expect(complete).toBeDisabled();
  await page.keyboard.press('F9');
  await expect(page.getByText('الخصم عدّى الحد المسموح')).toBeVisible();
  expect(await salesCount(request, owner)).toBe(before);

  // the same refusal with the till out of the way
  const meds = await (await request.get(`/api/medicines?branch_id=${branchId}`, { headers: owner })).json();
  const list = Array.isArray(meds) ? meds : meds.items || [];
  const med = list.find((m: any) => Number(m.selling_price) > 0 && !m.controlled_class);
  expect(med, 'الصيدلية ملهاش أدوية في الـseed').toBeTruthy();
  const price = Number(med.selling_price);
  const discount = Math.round(price * 12) / 100;
  const refused = await request.post('/api/sales', {
    headers: { ...cashier, 'Idempotency-Key': `qc-cap-${Date.now()}` },
    data: {
      branch_id: branchId,
      items: [{ medicine_id: med.id, quantity: 1, unit: 'box', unit_price: price, discount_amount: 0 }],
      discount_amount: discount,
      payment_method: 'cash',
      amount_paid: Math.round((price - discount) * 100) / 100,
    },
  });
  expect(refused.status()).toBe(403);
  expect((await refused.json()).code).toBe('discount_cap_cashier');
  expect(await salesCount(request, owner)).toBe(before);
});
