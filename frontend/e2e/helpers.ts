import { Page, expect } from '@playwright/test';

export async function login(page: Page, username: string, password: string) {
  // these specs assert English UI strings; the app is Arabic-first by default (#289)
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill(username);
  await page.locator('input[type="password"]').first().fill(password);
  await page.getByRole('button', { name: 'Sign In' }).click();
  // logged in once the sidebar navigation appears
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

export function navItem(page: Page, label: string) {
  return page.getByRole('navigation').getByText(label, { exact: true });
}
