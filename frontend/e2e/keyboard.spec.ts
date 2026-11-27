import { test, expect } from '@playwright/test';
import { login, navItem } from './helpers';

test('skip link is the first tab stop and moves focus to the content', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press('Tab');
  const skip = page.getByRole('link', { name: 'Skip to content' });
  await expect(skip).toBeFocused();
  await expect(skip).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(page.locator('#main-content')).toBeFocused();
});

test('change-password dialog: focus in, Escape closes, focus returns to the opener', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  const opener = page.getByRole('button', { name: 'Change password' });
  await opener.focus();
  await page.keyboard.press('Enter');
  const dlg = page.getByRole('dialog', { name: 'Change password' });
  await expect(dlg).toBeVisible();
  await expect(page.getByLabel('Current password')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dlg).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test('PIN dialog: Enter submits the form and the error is announced as an alert', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  await page.getByRole('button', { name: 'Quick-switch PIN' }).click();
  await page.getByLabel('Current password').fill('not-the-password');
  await page.getByLabel('PIN', { exact: true }).fill('4821');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('alert')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('add-branch and new-supplier dialogs close on Escape and give focus back', async ({ page }) => {
  await login(page, 'admin', 'admin123');

  await navItem(page, 'Branch Management').click();
  const addBranch = page.getByRole('button', { name: 'Add Branch' });
  await addBranch.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByRole('dialog').locator('input').first()).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(addBranch).toBeFocused();

  await navItem(page, 'Suppliers & Purchasing').click();
  const newSupplier = page.getByRole('button', { name: 'New Supplier' });
  await newSupplier.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(newSupplier).toBeFocused();
});
