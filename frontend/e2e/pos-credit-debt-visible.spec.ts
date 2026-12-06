import { test, expect } from '@playwright/test';

// #1473: a cashier has to read what the customer already owes at the moment he decides to extend credit, so the
// debt line belongs under the آجل button in the tender bar, and it has to be on screen at 1366x768.
// #1527's first version put it at the bottom of the payment panel, where its box started at y=815 in a 768px viewport
// and only showed up after scrolling to the bottom edge. The reworked #1527 moved it into the tender bar, directly
// under the button; this test is the measurement of that placement, so a later layout change cannot push it back
// below the fold without a red test. A correct string in an invisible place is still a cashier who cannot answer
// "عليا كام؟".

const API = 'http://127.0.0.1:8000';

async function openShift(request: any) {
  const login = await request.post(API + '/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  const { access_token } = await login.json();
  const h = { Authorization: `Bearer ${access_token}` };
  const cur = await request.get(API + '/api/shifts/current?branch_id=1', { headers: h });
  if (!(await cur.json()).shift) {
    await request.post(API + '/api/shifts/open', { headers: h, data: { branch_id: 1, opening_cash: 100 } });
  }
  const list = await request.get(API + '/api/customers?search=Hassan&limit=5', { headers: h });
  const rows = await list.json();
  const withDebt = rows.find((c: any) => Number(c.debt_balance) > 0) || rows[0];
  return withDebt as { id: number; name_en: string; name_ar: string; debt_balance: number; credit_limit: number | null };
}

function paper(n: number) {
  return n.toFixed(2).replace(/[0-9]/g, (d) => '٠١٢٣٤٥٦٧٨٩'[Number(d)]).replace('.', '٫');
}

test('the customer debt sits under the آجل button and is on screen at 1366x768', async ({ page, request }) => {
  const customer = await openShift(request);
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 45_000 });
  await page.goto('/#/pos', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(2500);

  const custInput = page.locator('input[placeholder*="عميل"]').first();
  await custInput.click();
  await custInput.fill((customer.name_ar || customer.name_en).split(' ')[0]);
  await page.waitForTimeout(1200);
  await page.keyboard.press('Enter'); // the first match, the keyboard path a cashier takes
  await page.waitForTimeout(600);

  const creditBtn = page.getByRole('button', { name: 'آجل', exact: true }).first();
  await expect(creditBtn).toBeVisible();
  await creditBtn.click();
  await page.waitForTimeout(400);

  const debt = page.locator('[data-testid="customer-debt"]').first();
  await expect(debt).toBeVisible();
  // the number is the customer's own balance, printed the way the till prints money
  await expect(debt).toContainText(paper(Number(customer.debt_balance)));

  const geo = await page.evaluate(() => {
    const d = document.querySelector('[data-testid="customer-debt"]')!.getBoundingClientRect();
    const btn = Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').trim() === 'آجل')!;
    const b = btn.getBoundingClientRect();
    return {
      debt: { top: d.top, bottom: d.bottom, left: d.left, right: d.right },
      credit: { top: b.top, bottom: b.bottom, left: b.left, right: b.right },
      win: { w: window.innerWidth, h: window.innerHeight },
    };
  });

  // on screen, whole, with no scrolling: this is the assertion the old placement failed
  expect(geo.debt.top).toBeGreaterThanOrEqual(0);
  expect(geo.debt.bottom).toBeLessThanOrEqual(geo.win.h);
  expect(geo.debt.left).toBeGreaterThanOrEqual(0);
  expect(geo.debt.right).toBeLessThanOrEqual(geo.win.w);
  // and it is next to the credit button, not at the far end of the panel
  expect(geo.credit.bottom).toBeLessThanOrEqual(geo.win.h);
  expect(geo.debt.top).toBeGreaterThanOrEqual(geo.credit.bottom - 1);
  expect(geo.debt.top - geo.credit.bottom).toBeLessThanOrEqual(120);
  expect(Math.abs(geo.debt.left - geo.credit.left)).toBeLessThanOrEqual(24);
});
