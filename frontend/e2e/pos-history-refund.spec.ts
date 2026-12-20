import { test, expect, APIRequestContext, Page } from './fixtures';
import { cashierMedicines } from './helpers';

// #2393: a returned invoice read «مكتملة» in «سجل الفواتير والمرتجعات» with no amount, so the only place the money
// showed was the shift drawer at the end of the day. The row now says «مرتجع جزئي» / «مرتجع كامل» and prints the
// money beside it, next to what the customer paid: "مرتجع 68.00 من 400.00" is 68 back out of 400, not a wrong
// number on a 400 invoice (the gap between a payment and a refund is #2387, measured separately).
//
// The badge is longer than «مكتملة» in both languages and the row has one more line, so the second half of this spec
// is the layout: at 1366 and at 1024 the badge and the amount must stay inside their cell, with nothing cut and no
// page-level sideways scroll.

const AR = (n: number) => n.toLocaleString('ar-EG', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

type Till = { headers: Record<string, string>; branchId: number };

async function till(request: APIRequestContext): Promise<Till> {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const headers = { Authorization: `Bearer ${adm.access_token}` } as Record<string, string>;
  const current = await (await request.get('/api/shifts/current', { headers })).json();
  if (!current.shift) {
    const opened = await request.post('/api/shifts/open', { headers, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(opened.ok(), 'shift open: ' + (await opened.text())).toBeTruthy();
  }
  return { headers, branchId: adm.user.branch_id as number };
}

/** Two different medicines the branch can sell by the box right now. */
async function twoMedicines(request: APIRequestContext, branchId: number, headers: Record<string, string>) {
  const meds = await cashierMedicines<any>(request, branchId, headers);
  const sellable = meds.filter((m) => m.name_en && (m.available_quantity || 0) >= 1);
  const seen = new Set<number>();
  const picked: number[] = [];
  for (const m of sellable) {
    if (seen.has(m.id)) continue;
    seen.add(m.id);
    picked.push(m.id);
    if (picked.length === 2) break;
  }
  expect(picked.length, 'the seed has no two medicines on the shelf').toBe(2);
  return picked;
}

async function sell(request: APIRequestContext, t: Till, medicineIds: number[]) {
  const made = await request.post('/api/sales', {
    headers: t.headers,
    data: {
      branch_id: t.branchId, payment_method: 'cash', amount_paid: 100000,
      items: medicineIds.map((id) => ({ medicine_id: id, unit: 'box', quantity: 1 })),
    },
  });
  expect(made.ok(), 'sale: ' + (await made.text())).toBeTruthy();
  return made.json();
}

async function takeBack(request: APIRequestContext, t: Till, sale: any, lineIndex: number) {
  const line = sale.items[lineIndex];
  const r = await request.post(`/api/sales/${sale.id}/returns`, {
    headers: t.headers,
    data: { items: [{ sale_item_id: line.id, quantity: 1, unit: 'box', condition: 'sellable' }], reason: 'e2e #2393' },
  });
  expect(r.ok(), 'return: ' + (await r.text())).toBeTruthy();
  return r.json();
}

async function enterTill(page: Page, width: number) {
  await page.setViewportSize({ width, height: 768 });
  await page.addInitScript(() => {
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_theme', 'light');
  });
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('cashier');
  await page.locator('input[type="password"]').first().fill('cash123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

/** The history tab of the till. Safe to call again after a reload: the session and the route are already there. */
async function openHistoryTab(page: Page) {
  const nudge = page.getByRole('button', { name: /بعدين|Later/ });
  if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
  if (!(await page.getByText(/أصناف الفاتورة/).first().isVisible().catch(() => false))) {
    await page.getByRole('navigation').getByText('نقطة البيع (الكاشير)', { exact: true }).click();
  }
  await expect(page.getByText(/أصناف الفاتورة/).first()).toBeVisible({ timeout: 20_000 });
  await page.getByRole('button', { name: /سجل الفواتير والمرتجعات/ }).click();
}

const rowOf = (page: Page, invoice: string) => page.locator('tbody tr', { hasText: invoice }).first();

/** Nothing in the row is cut: the badge and the amount fit their cell, and the page does not scroll sideways. */
async function expectNothingCut(page: Page, invoice: string) {
  const row = rowOf(page, invoice);
  for (const id of ['sale-status', 'refund-amount']) {
    const el = row.getByTestId(id);
    await expect(el).toBeVisible();
    const box = await el.evaluate((e) => ({ sw: e.scrollWidth, cw: e.clientWidth }));
    expect(box.sw, `${id} is cut at this width`).toBeLessThanOrEqual(box.cw + 1);
  }
  const outside = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(outside, 'the page scrolls sideways').toBeLessThanOrEqual(1);
  // the amount line sits under the badge, inside the same cell, not pushed into the next column
  const cell = await row.getByTestId('sale-status').evaluate((el) => {
    const td = el.closest('td') as HTMLElement;
    const r = td.getBoundingClientRect();
    return { x: r.x, width: r.width };
  });
  for (const id of ['sale-status', 'refund-amount']) {
    const box = await row.getByTestId(id).boundingBox();
    expect(box, `${id} has a box`).toBeTruthy();
    expect(box!.x, `${id} starts left of its cell`).toBeGreaterThanOrEqual(cell.x - 1);
    expect(box!.x + box!.width, `${id} runs into the next column`).toBeLessThanOrEqual(cell.x + cell.width + 1);
  }
}

test('the history row says what came back, and out of what', async ({ page, request }) => {
  const t = await till(request);
  const [a, b] = await twoMedicines(request, t.branchId, t.headers);

  // one line of two comes back: a partial refund, and the money is smaller than what the customer paid
  const partial = await sell(request, t, [a, b]);
  const posted = await takeBack(request, t, partial, 0);
  // the whole of a one-line invoice comes back: a full refund
  const full = await sell(request, t, [a]);
  await takeBack(request, t, full, 0);

  await enterTill(page, 1366);
  await openHistoryTab(page);

  const partialRow = rowOf(page, partial.invoice_number);
  await expect(partialRow.getByTestId('sale-status')).toHaveText('مرتجع جزئي');
  await expect(partialRow.getByTestId('refund-amount')).toContainText(AR(Number(posted.refund_amount)));
  await expect(partialRow.getByTestId('refund-amount')).toContainText('من');
  await expect(partialRow.getByTestId('refund-amount')).toContainText(AR(Number(partial.total_amount)));

  const fullRow = rowOf(page, full.invoice_number);
  await expect(fullRow.getByTestId('sale-status')).toHaveText('مرتجع كامل');
  await expect(fullRow.getByTestId('refund-amount')).toContainText(AR(Number(full.total_amount)));

  // an invoice that is fully back has nothing left to take back: no return button, or the till offers a return the
  // server will refuse. A partly returned one still offers it.
  const returnButton = (row: ReturnType<typeof rowOf>) => row.getByRole('button', { name: 'مرتجع مُصرَّح' });
  await expect(returnButton(fullRow)).toHaveCount(0);
  await expect(returnButton(partialRow)).toHaveCount(1);

  // an invoice nobody returned still reads «مكتملة», with no refund line
  const untouched = await sell(request, t, [b]);
  await page.reload();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await openHistoryTab(page);
  const cleanRow = rowOf(page, untouched.invoice_number);
  await expect(cleanRow.getByTestId('sale-status')).toHaveText('مكتملة');
  await expect(cleanRow.getByTestId('refund-amount')).toHaveCount(0);
});

test('the refund badge fits its cell at 1366 and at 1024', async ({ page, request }) => {
  const t = await till(request);
  const [a, b] = await twoMedicines(request, t.branchId, t.headers);
  const sale = await sell(request, t, [a, b]);
  await takeBack(request, t, sale, 0);

  for (const width of [1366, 1024]) {
    if (width === 1366) {
      await enterTill(page, width);
    } else {
      await page.setViewportSize({ width, height: 768 });
      await page.reload();
      await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    }
    await openHistoryTab(page);
    await expect(rowOf(page, sale.invoice_number).getByTestId('sale-status')).toHaveText('مرتجع جزئي');
    await expectNothingCut(page, sale.invoice_number);
    await page.screenshot({ path: `/tmp/shots/history-refund-${width}.png`, fullPage: false });
  }
});
