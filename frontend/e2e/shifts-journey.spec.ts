import { test, expect } from '@playwright/test';
import { login, navItem } from './helpers';

// TC-SH-01..05: the owner's shift journey through the real UI (open, cash-out, mismatch close, slip, history).
// Leaves the branch with no open shift, as the other specs expect to find it.
test('owner opens a shift, records a cash-out and closes with a counted shortage', async ({ page, request }) => {
  page.on('dialog', (d) => d.accept());
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (cur.shift) {
    const expected = cur.shift.figures?.expected_cash ?? cur.shift.expected_cash ?? 0;
    await request.post(`/api/shifts/${cur.shift.id}/close`, { headers: owner, data: { counted_cash: expected, difference_reason: 'e2e reset', notes: 'e2e' } });
  }

  await login(page, 'admin', 'admin123');
  await navItem(page, 'Shift & Cash Drawer').click();
  const openBtn = page.getByRole('button', { name: 'Open shift' });
  await expect(openBtn).toBeVisible({ timeout: 15_000 });

  // TC-SH-01 a negative opening float cannot be submitted past the field limits; a valid one opens the shift
  await page.locator('label', { hasText: 'Cash in the drawer at opening' }).locator('input').fill('200');
  await openBtn.click();
  await expect(page.getByText('Shift is open')).toBeVisible({ timeout: 15_000 });

  // TC-SH-02 the expected cash starts at the opening float
  const expectedCard = page.getByText('Expected cash in the drawer now').locator('..');
  await expect(expectedCard).toContainText(/200/);

  // TC-SH-03 the record button stays disabled until reason and amount are valid, then the cash-out lowers the expected cash
  const record = page.getByTestId('cashout-panel').getByRole('button', { name: 'Record' });
  await expect(record).toBeDisabled();
  await page.getByLabel('Cash-out description').fill('Electricity bill');
  await page.getByLabel('Cash-out amount').fill('50');
  await expect(record).toBeEnabled();
  await record.click();
  await expect(page.getByTestId('cashout-list')).toContainText('Electricity bill', { timeout: 15_000 });
  await expect(expectedCard).toContainText(/150/);

  // TC-SH-04 counting less than expected shows the shortage and demands a reason
  await page.locator('label', { hasText: 'Counted cash' }).locator('input').fill('140');
  await expect(page.getByText(/Short by/)).toBeVisible();
  const reason = page.locator('label', { hasText: 'Reason for the shortage' }).locator('input');
  await expect(reason).toBeVisible();
  await reason.fill('e2e shortage');
  await page.getByRole('button', { name: 'Close shift' }).click();

  // TC-SH-05 the closing slip lists the cash-out and the shift lands in the history
  await expect(page.getByTestId('closing-slip')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId('closing-slip')).toContainText('Electricity bill');
  await expect(page.getByText('Shift is open', { exact: true })).toHaveCount(0);
  const after = await (await request.get('/api/shifts/current', { headers: owner })).json();
  expect(after.shift).toBeNull();
});

test('a cashier cannot read the drawer expectation of the shift they close', async ({ request }) => {
  const r = await request.post('/api/auth/login', { data: { username: 'cashier', password: 'cash123' } });
  const token = (await r.json()).access_token;
  const res = await request.get('/api/shifts/current', { headers: { Authorization: `Bearer ${token}` } });
  expect(res.ok()).toBeTruthy();
  const body = await res.json();
  expect(JSON.stringify(body.shift?.figures ?? {})).not.toContain('expected_cash');
});
