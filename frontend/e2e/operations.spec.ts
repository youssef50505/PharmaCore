import { test, expect } from '@playwright/test';
import { login, navItem } from './helpers';

test('admin can execute an inter-branch stock transfer', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Branch Management').click();
  await expect(page.getByRole('heading', { name: 'Inter-Branch Stock Transfer' })).toBeVisible({ timeout: 15_000 });

  const form = page.locator('form', { has: page.getByRole('button', { name: 'Execute FEFO Transfer' }) });
  await form.locator('select').filter({ hasText: '-- Select Medicine --' }).selectOption({ index: 1 });
  await form.locator('input[placeholder="Quantity"]').fill('3');
  await form.locator('input[placeholder="Transfer notes"]').fill('e2e transfer');
  await form.getByRole('button', { name: 'Execute FEFO Transfer' }).click();

  await expect(page.getByText(/Stock transfer completed: TR-/)).toBeVisible({ timeout: 15_000 });
  // the ledger shows the new transfer
  await expect(page.locator('td').filter({ hasText: /^TR-\d{4}-\d+$/ }).first()).toBeVisible();
});

test('barcode lookup finds the medicine and send-to-POS adds it to the cart', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Barcode & QR Studio').click();
  await page.locator('input[placeholder*="barcode" i]').fill('6221001000014');
  await page.getByRole('button', { name: 'Lookup Barcode' }).click();

  // Panadol Extra is the seeded medicine for this barcode
  await expect(page.getByRole('heading', { name: 'Panadol Extra' })).toBeVisible({ timeout: 15_000 });

  await page.getByRole('button', { name: 'Send to POS' }).click();

  // lands on the POS register with the item already in the open invoice
  await expect(page.getByText('Invoice items (1)')).toBeVisible({ timeout: 15_000 });
  await expect(page.locator('table', { hasText: 'Panadol Extra' })).toBeVisible();
});

test('employee can check in and out from My Hours', async ({ page }) => {
  await login(page, 'delivery', 'deliver123');

  await navItem(page, 'My Hours').click();
  const toggle = page.getByRole('button', { name: /^Check (in|out)$/ });
  await expect(toggle).toBeVisible({ timeout: 15_000 });

  const wasCheckedIn = (await toggle.textContent())?.includes('out');
  await toggle.click();
  const flipped = page.getByRole('button', { name: wasCheckedIn ? 'Check in' : 'Check out' });
  await expect(flipped).toBeVisible({ timeout: 15_000 });

  // restore the initial state so reruns behave the same
  await flipped.click();
  await expect(page.getByRole('button', { name: wasCheckedIn ? 'Check out' : 'Check in' })).toBeVisible({ timeout: 15_000 });
});

test('admin can correct an attendance record', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Employees & Shifts').click();
  const fixBtn = page.getByTitle('Correct times').first();
  await expect(fixBtn).toBeVisible({ timeout: 15_000 });
  await fixBtn.click();

  const modal = page.locator('div.fixed.inset-0', { has: page.getByRole('heading', { name: /Correct attendance/ }) });
  await expect(modal).toBeVisible();

  // Correct the times: move check-in one hour earlier. Moving it earlier keeps
  // the time in the past (the API rejects future times) whatever the browser
  // timezone, and avoids same-minute check-in/check-out collisions.
  const inInput = modal.locator('input[type="datetime-local"]').first();
  const inVal = await inInput.inputValue();
  const earlier = new Date(new Date(inVal).getTime() - 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  await inInput.fill(`${earlier.getFullYear()}-${pad(earlier.getMonth() + 1)}-${pad(earlier.getDate())}T${pad(earlier.getHours())}:${pad(earlier.getMinutes())}`);
  await modal.getByRole('button', { name: 'Save', exact: true }).click();

  await expect(page.getByText('Attendance corrected')).toBeVisible({ timeout: 15_000 });
  await expect(modal).toHaveCount(0);
});

test('admin can create an employee account and deactivate it', async ({ page }) => {
  const username = `e2euser${Date.now() % 1000000}`;
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Employees & Shifts').click();
  await page.getByRole('button', { name: 'Add Employee', exact: true }).click();

  const modal = page.locator('div.fixed.inset-0', { has: page.getByRole('heading', { name: 'Add Employee' }) });
  await expect(modal).toBeVisible();
  await modal.locator('input[placeholder="Username *"]').fill(username);
  await modal.locator('input[placeholder="Password *"]').fill('e2e-pass-123');
  await modal.locator('input[placeholder="Full Name (EN) *"]').fill('E2E Temp User');
  await modal.locator('input[placeholder="الاسم بالكامل (AR) *"]').fill('مستخدم اختبار');
  await modal.locator('select').first().selectOption({ label: 'Delivery' });
  await modal.getByRole('button', { name: 'Create Account' }).click();

  await expect(page.getByText('Employee account created')).toBeVisible({ timeout: 15_000 });

  const row = page.locator('tr', { hasText: `@${username}` });
  await expect(row).toBeVisible({ timeout: 15_000 });
  await row.getByRole('button', { name: 'Active', exact: true }).click();
  await expect(page.getByText('Deactivated', { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(row.getByRole('button', { name: 'Disabled', exact: true })).toBeVisible();
});
