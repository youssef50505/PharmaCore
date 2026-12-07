import { expect, test } from '@playwright/test';
import { addItem } from './posSearch';

/**
 * The two halves of #2210 were tested apart: a vitest pinned the body the till builds, and the contract tests pinned
 * what the server does with a body. Nothing sold anything, so a till that states 0 on a rated shop, or a server that
 * charges the shop's rate and stores none, left every test in the repo green while the month's VAT came out at zero.
 * This is the sale that closes that gap.
 *
 * The numbers are the ones the rule is written for: a 100.00 line on a 14% shop is 14.00 of tax and 114.00 paid.
 * The seeded catalogue has one line taxed at the shop's rate (the medicines are exempt, a cosmetic is not), so that
 * line is priced at 100.00 for the sale and put back afterwards - the rest of the suite sells the seeded catalogue.
 */
test('a sale on a 14% shop is stored at 14%, and the month reports the tax', async ({ page, request }) => {
  const login = async (username: string, password: string) =>
    (await (await request.post('/api/auth/login', { data: { username, password } })).json()) as any;
  const bearer = (t: string) => ({ Authorization: `Bearer ${t}` });

  const adm = await login('admin', 'admin123');
  const owner = bearer(adm.access_token);
  const cashApi = await login('cashier', 'cash123');
  const setRate = (v: string) => request.put('/api/settings', { headers: owner, data: { settings: { tax_rate: v } } });
  // the return is filed for a month, and the backend keeps Africa/Cairo wall time (app.core.clock)
  const month = new Date().toLocaleString('sv-SE', { timeZone: 'Africa/Cairo' }).slice(0, 7);
  const vat = async () => (await (await request.get(`/api/reports/vat?month=${month}`, { headers: owner })).json()) as any;

  const catalogue = (await (await request.get('/api/medicines?search=Herbal&limit=20', { headers: owner })).json()) as any[];
  const taxed = catalogue.find((m) => m.name_en === 'Herbal Shampoo 400ml');
  expect(taxed, 'the seeded cosmetic that is taxed at the shop rate is missing from the catalogue').toBeTruthy();
  const seededPrice = taxed.selling_price;

  try {
    expect((await setRate('14')).ok()).toBeTruthy();
    expect((await request.put(`/api/medicines/${taxed.id}`, { headers: owner, data: { selling_price: 100 } })).ok()).toBeTruthy();
    const opened = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: cashApi.user.branch_id, opening_cash: 500 } });
    expect(opened.ok(), await opened.text()).toBeTruthy();
    const before = await vat();

    // the till, as the cashier sees it
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('cashier');
    await page.locator('input[type="password"]').first().fill('cash123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    const nudge = page.getByRole('button', { name: 'بعدين' });
    if (await nudge.isVisible({ timeout: 3000 }).catch(() => false)) await nudge.click();

    await page.getByRole('navigation').getByText('نقطة البيع (الكاشير)', { exact: true }).click();
    await addItem(page, 'Herbal');

    // what the till sends. A zero here is the regression: the server would charge the shop's rate and the screen
    // would still print the right tax, so the sale has to be read back from the server, not from the receipt.
    const posting = page.waitForRequest((r) => r.url().includes('/api/sales') && r.method() === 'POST');
    await page.keyboard.press('F9');
    const sent = (await posting).postDataJSON() as any;
    expect(sent.tax_rate, 'the till stated no rate: the sale would be charged the shop rate without stating it').toBe(14);

    const toast = page.getByText(/تم إصدار الفاتورة INV-/).first();
    await expect(toast).toBeVisible({ timeout: 15_000 });
    const invoice = ((await toast.textContent()) || '').match(/INV-[\w-]+/)![0];

    // the invoice as the server stored it
    const sales = (await (await request.get(`/api/sales?q=${invoice}&limit=5`, { headers: owner })).json()) as any[];
    const sale = sales.find((s) => s.invoice_number === invoice);
    expect(sale, `the invoice ${invoice} the till printed is not on the server`).toBeTruthy();
    expect(sale.subtotal).toBeCloseTo(100, 2);
    expect(sale.tax_amount).toBeCloseTo(14, 2);
    expect(sale.total_amount).toBeCloseTo(114, 2);

    // the month's return moved by this sale and by nothing else: 100.00 more base, 14.00 more tax collected, and no
    // new line without a rate - a line stored with no rate is what the sheet reports as lines_without_rate (#2160)
    const after = await vat();
    expect(after.taxable_sales - before.taxable_sales, 'the sale did not reach the taxable base').toBeCloseTo(100, 2);
    expect(after.tax_collected - before.tax_collected, 'the tax the shop charged is not in the return').toBeCloseTo(14, 2);
    expect(after.lines_without_rate, 'the sale was stored with no rate at all').toBe(before.lines_without_rate);
  } finally {
    await setRate('0');
    await request.put(`/api/medicines/${taxed.id}`, { headers: owner, data: { selling_price: seededPrice } });
  }
});
