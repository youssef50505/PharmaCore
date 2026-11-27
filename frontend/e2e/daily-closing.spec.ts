import { test, expect } from '@playwright/test';
import { login, navItem } from './helpers';

test('owner sees the daily closing with its reconciliation and exports', async ({ page }) => {
  await login(page, 'admin', 'admin123');
  await navItem(page, 'Financial Management').click();
  const card = page.getByRole('region', { name: 'Daily closing' });
  await expect(card).toBeVisible({ timeout: 15_000 });
  await expect(card.getByText('Net sales')).toBeVisible();
  await expect(card.getByText(/Drawer matches the records|Reconciliation needs review/)).toBeVisible();
  const download = page.waitForEvent('download');
  await card.getByRole('button', { name: 'PDF' }).click();
  expect((await download).suggestedFilename()).toMatch(/^pharmacore_daily_closing_\d{4}-\d{2}-\d{2}\.pdf$/);
});

test('the daily closing endpoint is closed to a cashier', async ({ page, request }) => {
  const r = await request.post('http://127.0.0.1:8000/api/auth/login', { data: { username: 'cashier', password: 'cash123' } });
  const token = (await r.json()).access_token;
  const res = await request.get('http://127.0.0.1:8000/api/finance/daily-closing', { headers: { Authorization: `Bearer ${token}` } });
  expect(res.status()).toBe(403);
});
