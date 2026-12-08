import { test, expect } from '@playwright/test';
import { login, navItem } from './helpers';

// Real end-to-end proof for the settlement retry seam: the actual page, the actual Idempotency-Key
// middleware, a real sqlite database.
//
// The failure injected here is the decisive one: the first POST is FORWARDED to the server (so the
// settlement is committed) and only its ANSWER is discarded, which is what a dropped connection looks
// like to the person. The retry then has to replay the stored answer instead of booking the money twice.
test('a committed settlement whose answer is lost is replayed, not booked twice', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  const setup = await page.evaluate(async () => {
    const token = localStorage.getItem('pharmacore_token');
    const call = async (path: string, init: any = {}) => {
      const r = await fetch(path, {
        ...init,
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...(init.headers || {}) },
      });
      return { status: r.status, body: await r.json().catch(() => null) };
    };
    const stamp = Date.now();
    // the signed-in user's own branch: `/api/medicines` without one answers from the default branch, and a medicine
    // this cashier's register never lists is not the path the screen takes (#2333).
    const me = await call('/api/auth/me');
    const branchId = me.body.branch_id;
    await call('/api/shifts/open', { method: 'POST', body: JSON.stringify({ branch_id: branchId, opening_cash: 100 }) });
    const meds = await call(`/api/medicines?branch_id=${branchId}&limit=500`);
    const med = (meds.body?.items || meds.body || [])[0];
    const co = await call('/api/insurance/companies', { method: 'POST', body: JSON.stringify({ name_en: `E2E Ins ${stamp}`, default_coverage_pct: 80 }) });
    const cu = await call('/api/customers', { method: 'POST', body: JSON.stringify({ name_en: `E2E Cust ${stamp}`, phone: `011${String(stamp).slice(-8)}`, address: '12 Nile Street' }) });
    const pol = await call(`/api/customers/${cu.body.id}/policies`, { method: 'POST', body: JSON.stringify({ company_id: co.body.id, member_no: 'M-E2E', coverage_pct: 80 }) });
    const sale = await call('/api/sales', {
      method: 'POST',
      body: JSON.stringify({ branch_id: branchId, customer_id: cu.body.id, payment_method: 'cash', amount_paid: 100000, insurance_policy_id: pol.body.id, items: [{ medicine_id: med.id, quantity: 2 }] }),
    });
    return { companyName: co.body?.name_en, companyId: co.body?.id, share: sale.body?.insurance?.company_share, saleStatus: sale.status, saleError: sale.body };
  });

  expect(setup.saleStatus, JSON.stringify(setup.saleError)).toBe(200);
  const share = Number(setup.share);
  expect(share).toBeGreaterThan(0);

  const settlements = () => page.evaluate(async (id) => {
    const token = localStorage.getItem('pharmacore_token');
    const r = await fetch(`/api/insurance/companies/${id}/statement`, { headers: { Authorization: `Bearer ${token}` } });
    const j = await r.json();
    return j.settlements.map((s: any) => ({ id: s.id, amount: s.amount }));
  }, setup.companyId);

  const keys: string[] = [];
  const replayHeaders: string[] = [];
  let attempt = 0;
  await page.route('**/api/insurance/companies/*/settlements', async (route) => {
    const req = route.request();
    if (req.method() !== 'POST') return route.continue();
    keys.push(req.headers()['idempotency-key'] || '');
    attempt += 1;
    // forward to the real backend first, so the settlement is actually written
    const response = await route.fetch();
    if (attempt === 1) {
      await route.abort('failed'); // the person never sees the answer
      return;
    }
    await route.continue(); // let the real answer through; the page records its headers
  });
  page.on('dialog', (d) => d.accept());
  page.on('response', async (r) => {
    if (r.request().method() === 'POST' && r.url().includes('/settlements')) replayHeaders.push(String(r.headers()['idempotent-replayed']));
  });

  await navItem(page, 'Insurance Accounts').click();
  const row = page.locator('tr', { hasText: setup.companyName });
  await expect(row).toBeVisible({ timeout: 20_000 });
  await row.getByRole('button', { name: 'Statement' }).click();
  await page.getByLabel('Amount received').fill(String(share));

  // first attempt: the server commits, the answer is lost
  await page.getByRole('button', { name: 'Record payment' }).click();
  await expect(page.getByText(/failed|error|network|timeout/i).first()).toBeVisible({ timeout: 15_000 });
  await expect.poll(async () => (await settlements()).length, { timeout: 15_000 }).toBe(1); // it really committed

  // the person presses it again with the same form: same key, so the answer is replayed
  await page.getByRole('button', { name: 'Record payment' }).click();
  await expect.poll(() => keys.length, { timeout: 15_000 }).toBe(2);

  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  await expect.poll(() => replayHeaders.length, { timeout: 10_000 }).toBeGreaterThan(0);
  expect(replayHeaders[replayHeaders.length - 1]).toBe('true'); // answered from the stored result, not re-run
  const after = await settlements();
  expect(after.length).toBe(1); // still one settlement, not two
  expect(after[0].amount).toBeCloseTo(share, 2);
});
