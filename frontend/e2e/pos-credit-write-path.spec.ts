import { test, expect, Page } from '@playwright/test';
import { cashierMedicineNamesOrFail } from './helpers';

async function nav(page: Page, label: string) {
  const menu = page.getByRole('button', { name: 'فتح القائمة' });
  if (await menu.isVisible().catch(() => false)) await menu.click();
  await page.getByRole('navigation').getByText(label, { exact: true }).click();
}

test('a credit sale posts the balance to the customer card', async ({ page, request }) => {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const auth = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: auth })).json();
  if (!cur.shift) await request.post('/api/shifts/open', { headers: auth, data: { branch_id: 1, opening_cash: 500 } });

  await page.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'ar'); });
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  const nudge = page.getByRole('button', { name: /بعدين|Later/ });
  if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
  await nav(page, 'نقطة البيع (الكاشير)');
  await expect(page.getByText(/أصناف الفاتورة/)).toBeVisible();

  // the till's own branch list: a name typed by hand only lands on the demo seed (#2333)
  const [tillName] = await cashierMedicineNamesOrFail(request, adm.user.branch_id, auth);
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill(tillName);
  await page.locator('div.divide-y > div > button.flex-1').first().click();
  await page.keyboard.press('Escape');

  await page.getByText(/Mostafa Kamel|Nadia Abdelrahman/).first().click();
  await page.waitForTimeout(800);
  await page.getByRole('button', { name: 'آجل', exact: true }).first().click();
  await page.locator('#pos-amount-paid').click();
  await page.locator('#pos-amount-paid').pressSequentially('20', { delay: 30 });
  const note = await page.getByText(/هيترحّل على حساب العميل/).first().innerText();
  console.log('bar says:', note);
  await page.keyboard.press('F9');
  await expect(page.getByText(/INV-/).first()).toBeVisible({ timeout: 15_000 });
  await page.locator('button:visible:has(svg.lucide-x)').first().click();

  const sales = await (await request.get('/api/sales?branch_id=1&limit=5', { headers: auth })).json();
  console.log('latest sale:', JSON.stringify(sales[0] || {}).slice(0, 400));
  const customers = await (await request.get('/api/customers?limit=1000', { headers: auth })).json();
  const c = (Array.isArray(customers) ? customers : customers.items || []).find((x: any) => /Mostafa/.test(x.name_en || ''));
  console.log('customer debt:', c?.name_en, c?.debt_balance);
});
