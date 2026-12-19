import { test, expect } from './fixtures';
import { login, navItem } from './helpers';

test('login as admin shows the full menu', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  for (const label of [
    'Dashboard', 'Point of Sale (POS)', 'Medicines', 'Suppliers & Purchasing',
    'Financial Management', 'Shift & Cash Drawer', 'Settings',
  ]) {
    await expect(navItem(page, label)).toBeVisible();
  }
});

test('login as cashier shows the merged assistant menu', async ({ page }) => {
  await login(page, 'cashier', 'cash123');

  // the cashier role merged into assistant: counter pages plus medicines and barcodes
  for (const label of ['Dashboard', 'Point of Sale (POS)', 'Medicines', 'Customers & Patients', 'My Hours', 'Shift & Cash Drawer', 'Notifications & Alerts', 'Barcode & QR Studio']) {
    await expect(navItem(page, label)).toBeVisible();
  }
  for (const label of ['Suppliers & Purchasing', 'Financial Management', 'Settings']) {
    await expect(navItem(page, label)).toHaveCount(0);
  }
});

test('admin can open and close a shift', async ({ page }) => {
  page.on('dialog', (d) => d.accept());
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Shift & Cash Drawer').click();

  const openBtn = page.getByRole('button', { name: 'Open shift' });
  const closeBtn = page.getByRole('button', { name: 'Close shift' });
  // wait until the current-shift state has loaded (either an open form or a close form)
  await expect(openBtn.or(closeBtn).first()).toBeVisible({ timeout: 15_000 });
  if (await openBtn.isVisible().catch(() => false)) {
    await page.locator('label', { hasText: 'Cash in the drawer at opening' }).locator('input').fill('100');
    await openBtn.click();
    await expect(page.getByText('Shift is open')).toBeVisible({ timeout: 15_000 });
  }

  // Count an amount no drawer can expect, so the close is a mismatch and the rule "a shortage or surplus needs a
  // written reason" is exercised on every run. The reason field is not optional: if it is gone, this test fails.
  await page.locator('label', { hasText: 'Counted cash' }).locator('input').fill('987654');
  const reasonInput = page.locator('label', { hasText: 'Reason for the shortage' }).locator('input');
  await expect(reasonInput).toBeVisible({ timeout: 5_000 });
  await reasonInput.fill('e2e smoke close');
  await page.getByRole('button', { name: 'Close shift' }).click();

  // the banner is the element that carries it, and it outlives a toast: a text locator here matched the toast and
  // the banner at once whenever the close ended sessions, which is a strict-mode violation rather than a slow page
  await expect(page.getByTestId('close-summary')).toContainText(/Shift closed/, { timeout: 15_000 });
  // the slip carries the reason that was written, so the reason reached the server and came back
  await expect(page.getByTestId('closing-slip')).toContainText('e2e smoke close');
  await expect(page.getByText('No shift is open')).toBeVisible();
});

test('admin can create a purchase order', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Suppliers & Purchasing').click();
  await page.getByRole('button', { name: 'New Purchase Order' }).click();

  const modal = page.locator('div.fixed.inset-0', {
    has: page.getByRole('heading', { name: 'Create Purchase Order' }),
  });
  await expect(modal).toBeVisible();

  const supplierSelect = modal.locator('select').filter({ hasText: '-- Select Supplier --' });
  await supplierSelect.selectOption({ index: 1 });

  const medicineSelect = modal.locator('select').filter({ hasText: '-- Medicine --' }).first();
  await medicineSelect.selectOption({ index: 1 });

  // by accessible name, not by placeholder: the quantity field's placeholder now names the unit ("Qty (boxes)")
  await modal.getByLabel('Quantity').first().fill('5');
  await modal.getByLabel('Unit cost').first().fill('12.5');

  await modal.getByRole('button', { name: 'Create Order' }).click();

  await expect(page.getByText('Purchase order created')).toBeVisible({ timeout: 15_000 });
  await expect(modal).toHaveCount(0);
});

test('charts render in Arabic (RTL) mode', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  await page.getByRole('button', { name: 'عربي', exact: true }).click();
  await page.getByRole('navigation').getByText('لوحة التحكم', { exact: true }).click();
  await page.waitForTimeout(2500);

  // the dashboard area chart must actually draw its series, not only the grid
  await expect(page.locator('.chart-series path').first()).toBeVisible({ timeout: 15_000 });
  expect(await page.locator('.chart-series path').count()).toBeGreaterThan(0);
});
