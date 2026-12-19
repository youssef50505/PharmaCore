import { test, expect, Page } from './fixtures';
import { login, navItem } from './helpers';

async function signOut(page: Page) {
  await page.getByTitle('Sign Out').click();
  await expect(page.getByRole('button', { name: 'Sign In' })).toBeVisible({ timeout: 15_000 });
}

test('role dashboards render role-specific content', async ({ page }) => {
  // cashier lands on the own-sales dashboard
  await login(page, 'cashier', 'cash123');
  await expect(page.getByText('My sales today')).toBeVisible({ timeout: 15_000 });
  await signOut(page);

  // the pharmacist (which absorbed the old shift-manager role when roles became four)
  // also gets the own-sales dashboard, and never the owner's cost figures
  await login(page, 'pharmacist', 'pharma123');
  await expect(page.getByText('My sales today')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('Stock Cost Value')).toHaveCount(0);
  await signOut(page);

  // delivery sees the hours summary instead of sales figures
  await login(page, 'delivery', 'deliver123');
  await expect(page.getByText('My hours this month')).toBeVisible({ timeout: 15_000 });
});

test('admin can refund a completed sale and stock is restored', async ({ page, request }) => {
  page.on('dialog', (d) => d.accept());
  // returns need an open shift in the branch (since #150); open one for the owner and close it again at the end
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const current = await (await request.get('/api/shifts/current', { headers: owner })).json();
  let openedShiftId: number | null = null;
  if (!current.shift) {
    const opened = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });
    expect(opened.ok()).toBeTruthy();
    openedShiftId = (await opened.json()).id;
  }
  try {
    await refundWholeSale(page);
  } finally {
    if (openedShiftId !== null) {
      const fig = await (await request.get('/api/shifts/current', { headers: owner })).json();
      const expected = fig.shift?.expected_cash ?? fig.shift?.figures?.expected_cash ?? 500;
      await request.post(`/api/shifts/${openedShiftId}/close`, { headers: owner, data: { counted_cash: expected, difference_reason: '', notes: 'e2e' } });
    }
  }
});

async function refundWholeSale(page: Page) {
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Point of Sale (POS)').click();
  await page.getByRole('button', { name: 'Sales History & Refunds' }).click();

  await page.getByTitle('Authorized Return').first().click();
  // the dialog lists every line; give everything back so the invoice becomes refunded
  // (text inputs clamped to what is left: filling a big number returns the whole line)
  const qtyInputs = page.getByRole('dialog', { name: /Return items/ }).locator('input[inputmode=numeric]');
  const n = await qtyInputs.count();
  for (let i = 0; i < n; i++) {
    await qtyInputs.nth(i).fill('99999');
  }
  // every line has to say what condition the goods came back in before the return can be confirmed (#2014)
  const conditions = page.getByRole('dialog', { name: /Return items/ }).locator('select');
  const c = await conditions.count();
  for (let i = 0; i < c; i++) {
    await conditions.nth(i).selectOption('sellable');
  }
  await page.screenshot({ path: '/tmp/e2e-shots/return-dialog.png' });
  await page.getByRole('button', { name: 'Confirm return' }).click();

  await expect(page.getByText('Return saved', { exact: true })).toBeVisible({ timeout: 15_000 });
  // the row says the invoice is fully back, with the money beside it: "Refunded" alone read as "completed" before
  // #2393, and a fully returned invoice keeps status completed, so the badge is read from the refund
  await expect(page.getByTestId('sale-status').filter({ hasText: 'Fully refunded' }).first()).toBeVisible();
  await expect(page.getByTestId('refund-amount').first()).toBeVisible();
}

test('supplier statement opens and deactivate rules are enforced', async ({ page }) => {
  page.on('dialog', (d) => d.accept());
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Suppliers & Purchasing').click();
  await page.getByRole('button', { name: /Suppliers & Payables/ }).click();

  // statement modal for Ibnsina Pharma (seeded with open purchase orders)
  const ibnCard = page.locator('div.bg-white.rounded-2xl').filter({ has: page.getByRole('heading', { name: 'Ibnsina Pharma' }) });
  await ibnCard.getByRole('button', { name: 'Statement' }).click();
  const modal = page.locator('div.fixed.inset-0', { has: page.getByRole('heading', { name: 'Statement: Ibnsina Pharma' }) });
  await expect(modal).toBeVisible({ timeout: 15_000 });
  await expect(modal.getByRole('heading', { name: /Purchase Orders \(\d+\)/ })).toBeVisible();
  await modal.locator('button:has(svg.lucide-x)').first().click();
  await expect(modal).toHaveCount(0);

  // a supplier with an outstanding balance cannot be deactivated (seeded balance: 6,836 EGP)
  await ibnCard.getByRole('button', { name: 'Deactivate' }).click();
  await expect(page.getByText(/Settle the outstanding balance/)).toBeVisible({ timeout: 15_000 });

  // a supplier with zero balance deactivates cleanly (seeded balance: 0)
  const ramcoCard = page.locator('div.bg-white.rounded-2xl').filter({ has: page.getByRole('heading', { name: 'Ramco Medical Distributors' }) });
  await ramcoCard.getByRole('button', { name: 'Deactivate' }).click();
  await expect(page.getByText('Supplier deactivated')).toBeVisible({ timeout: 15_000 });
  await expect(ramcoCard.getByText('Inactive')).toBeVisible();

  // restore the seeded state so reruns behave the same
  await ramcoCard.getByRole('button', { name: /Reactivate|تفعيل/ }).click();
  await expect(ramcoCard.getByRole('button', { name: 'Deactivate' })).toBeVisible({ timeout: 15_000 });
});

test('permission override deny hides the page from the employee', async ({ page }) => {
  const openPermModal = async () => {
    await navItem(page, 'Employees & Shifts').click();
    const row = page.locator('tr', { hasText: '@shift' });
    await row.getByTitle('Custom permissions').click();
    return page.locator('div.fixed.inset-0', { has: page.getByRole('heading', { name: /Custom permissions/ }) });
  };

  // admin denies the reports page for the shift manager
  await login(page, 'admin', 'admin123');
  let modal = await openPermModal();
  await expect(modal).toBeVisible({ timeout: 15_000 });
  await modal.getByText('Reports & Analytics', { exact: true }).locator('xpath=..').getByRole('button', { name: 'Deny', exact: true }).click();
  await modal.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Permissions updated')).toBeVisible({ timeout: 15_000 });

  // the shift manager no longer sees the page in his menu
  await signOut(page);
  await login(page, 'shift', 'shift123');
  await expect(navItem(page, 'Reports & Analytics')).toHaveCount(0);
  await expect(navItem(page, 'Dashboard')).toBeVisible();
  await expect(navItem(page, 'Suppliers & Purchasing')).toBeVisible();

  // restore the default so other tests and reruns are unaffected
  await signOut(page);
  await login(page, 'admin', 'admin123');
  modal = await openPermModal();
  await expect(modal).toBeVisible({ timeout: 15_000 });
  await modal.getByText('Reports & Analytics', { exact: true }).locator('xpath=..').getByRole('button', { name: 'Default', exact: true }).click();
  await modal.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Permissions updated')).toBeVisible({ timeout: 15_000 });

  // and the page is back
  await signOut(page);
  await login(page, 'shift', 'shift123');
  await expect(navItem(page, 'Reports & Analytics')).toBeVisible();
});
