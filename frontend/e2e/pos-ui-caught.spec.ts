import { test, expect, Page } from '@playwright/test';

// DIAGNOSTIC ONLY - do not merge, no PR for it. It answers one question: what does the register actually know
// about the shelf at the moment it puts a typed quantity back to 0 while the branch has stock?
//
// It types a quantity into the demo's own Panadol Extra line, six times, and prints every /api/medicines answer the
// page received, in order, with that medicine's figures. If an answer ever carries fewer tablets than the one before
// it, the cart is holding a catalogue that disagrees with the API and the clamp is explained; if every answer says
// 1008 and the value still goes to 0, the catalogue answers are not the cause.

async function openPos(page: Page) {
  await page.addInitScript(() => { localStorage.setItem('pharmacore_lang', 'en'); localStorage.setItem('pharmacore_theme', 'light'); });
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('cashier');
  await page.locator('input[type="password"]').first().fill('cash123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  const nudge = page.getByRole('button', { name: /بعدين|Later/ });
  if (await nudge.isVisible({ timeout: 2000 }).catch(() => false)) await nudge.click();
  const menu = page.getByRole('button', { name: 'Open menu' });
  if (await menu.isVisible().catch(() => false)) await menu.click();
  await page.getByRole('navigation').getByText('Point of Sale (POS)', { exact: true }).click();
  await expect(page.getByText('Invoice items (0)')).toBeVisible();
}

async function addPanadol(page: Page) {
  await page.keyboard.press('F2');
  await page.locator('div.fixed input[type=text]').fill('Panadol');
  const first = page.locator('div.divide-y > div > button.flex-1').first();
  await expect(first).toBeVisible({ timeout: 10_000 });
  await first.click();
  await page.keyboard.press('Escape');
}

test('diag: what the till is told about the shelf while a quantity is typed, six times', async ({ page, request }) => {
  const adm = await (await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json();
  const owner = { Authorization: `Bearer ${adm.access_token}` };
  const cur = await (await request.get('/api/shifts/current', { headers: owner })).json();
  if (!cur.shift) await request.post('/api/shifts/open', { headers: owner, data: { branch_id: adm.user.branch_id, opening_cash: 500 } });

  const seen: string[] = [];
  page.on('response', async (r) => {
    if (!/\/api\/medicines(\?|$)/.test(r.url())) return;
    try {
      const body = await r.json();
      const items = Array.isArray(body) ? body : body.items || [];
      const p = items.find((m: any) => /Panadol Extra/.test(m.name_en || ''));
      seen.push(`${seen.length + 1}. ${r.url()} -> ${p ? `${p.available_quantity} boxes / ${p.available_tablets} tablets` : `no Panadol row (${items.length} rows)`}`);
    } catch { seen.push(`${seen.length + 1}. ${r.url()} -> unreadable`); }
  });

  await openPos(page);
  const rounds: string[] = [];
  for (let i = 1; i <= 6; i++) {
    await addPanadol(page);
    await expect(page.getByText('Invoice items (1)')).toBeVisible();
    const boxes = page.getByLabel(/ - boxes$/).first();
    await boxes.fill('2');
    await page.waitForTimeout(300);
    rounds.push(`round ${i}: typed 2, kept ${await boxes.inputValue()}`);
    await page.keyboard.press('F8');
    await expect(page.getByText('Invoice items (0)')).toBeVisible();
  }
  console.log(`\n=== DIAG ROUNDS ===\n${rounds.join('\n')}\n=== DIAG ANSWERS (${seen.length}) ===\n${seen.join('\n')}\n`);
});
