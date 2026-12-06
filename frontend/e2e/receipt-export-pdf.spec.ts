import { test, expect, Page, APIRequestContext } from '@playwright/test';
import fs from 'fs';

// The receipt's "Export PDF" button has to produce a PDF. In the browser build it only opened the print
// dialog, so a pharmacist on the web app clicked it and got nothing; the server already serves the receipt
// PDF at /api/sales/{id}/receipt/pdf.

async function ensureShift(request: APIRequestContext) {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) {
    const r = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(r.ok()).toBeTruthy();
  }
}

async function ringOneSale(page: Page) {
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
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill('Panadol');
  await page.locator('div.divide-y > div > button.flex-1').first().click();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: /F9/ }).first()).toBeEnabled();
  await page.getByRole('button', { name: /F9/ }).first().click();
  await expect(page.getByRole('dialog').first()).toBeVisible({ timeout: 20_000 });
}

test('the receipt exports a PDF in the browser build', async ({ page, request }) => {
  await ensureShift(request);
  await ringOneSale(page);
  const dialog = page.getByRole('dialog').first();
  const exportBtn = dialog.locator('button').filter({ hasText: /تصدير PDF|Export PDF/ }).first();
  await expect(exportBtn).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 20_000 }),
    exportBtn.click(),
  ]);
  const path = await download.path();
  expect(path, 'the export produced no file').toBeTruthy();
  const head = fs.readFileSync(path!).subarray(0, 5).toString();
  expect(head, 'the exported file is not a PDF').toBe('%PDF-');
  expect(download.suggestedFilename()).toMatch(/\.pdf$/);
});
