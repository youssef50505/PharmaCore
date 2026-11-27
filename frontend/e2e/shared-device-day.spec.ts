import { expect, test } from '@playwright/test';

// One computer, one working day: the shift manager opens, the cashier switches in with a PIN and sells,
// the owner books a drawer expense, the shift closes (blind count), and the payroll export still works.
test('a full day on the shared device (Arabic)', async ({ page, request }) => {
  test.setTimeout(90_000);
  const shot = (name: string) => page.screenshot({ path: process.env.SHOT_DIR ? `${process.env.SHOT_DIR}/${name}.png` : undefined });
  const login = async (username: string, password: string, device = 'pc1') => {
    const r = await request.post('/api/auth/login', { data: { username, password }, headers: { 'X-Device-Id': device } });
    expect(r.ok(), `${username} login`).toBeTruthy();
    return r.json();
  };
  const bearer = (t: string, device = 'pc1') => ({ Authorization: `Bearer ${t}`, 'X-Device-Id': device });
  const admin = await login('admin', 'admin123', 'pc-owner');
  const A = bearer(admin.access_token, 'pc-owner');
  const setMode = (v: string) => request.put('/api/settings', { headers: A, data: { settings: { shared_device_mode: v, session_idle_lock_minutes: '30', session_pin_required: 'false' } } });
  const cash = await login('cashier', 'cash123', 'pc-setup');
  expect((await request.put('/api/auth/pin', { headers: bearer(cash.access_token, 'pc-setup'), data: { current_password: 'cash123', pin: '4821' } })).ok()).toBeTruthy();

  // start from a clean drawer: close any shift an earlier test left open
  const open = await (await request.get('/api/shifts/current', { headers: A })).json();
  if (open.shift) {
    await request.post(`/api/shifts/${open.shift.id}/close`, { headers: A, data: { counted_cash: open.shift.figures.expected_cash, notes: 'e2e cleanup' } });
  }
  await setMode('true');
  try {
    const phar = await login('pharmacist', 'pharma123', 'pc2'); // another person already on the machine
    page.on('response', async (r) => { if (r.status() === 401 || r.url().includes('/auth/switch')) console.log('RESP', r.status(), r.request().method(), r.url().replace(/^https?:\/\/[^/]+/, ''), (await r.text().catch(() => '')).slice(0, 160)); });
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('shift');
    await page.locator('input[type="password"]').first().fill('shift123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    const nudge = page.getByRole('button', { name: 'بعدين' });
    // the PIN nudge shows up a moment after login in shared mode
    await nudge.waitFor({ state: 'visible', timeout: 8_000 }).then(() => nudge.click()).catch(() => null);
    const token = () => page.evaluate(() => localStorage.getItem('pharmacore_token') as string);
    const smToken = await token();
    const smUser = await (await request.get('/api/auth/me', { headers: bearer(smToken) })).json();

    // 1. open the shift with the two employees
    const opened = await request.post('/api/shifts/open', { headers: bearer(smToken), data: { opening_cash: 500, member_ids: [cash.user.id, phar.user.id] } });
    expect(opened.ok(), await opened.text()).toBeTruthy();
    await page.getByRole('navigation').getByText('الشفت والدرج').click();
    await expect(page.getByText('الشفت مفتوح')).toBeVisible({ timeout: 15_000 });
    await shot('day-1-shift-open-ar');

    // 2. the cashier switches in with the PIN, no logout
    await page.getByLabel('تبديل المستخدم').first().click();
    const dialog = page.getByRole('dialog', { name: 'تبديل المستخدم' });
    await dialog.getByText(cash.user.full_name_ar).click();
    for (const d of ['4', '8', '2', '1']) await dialog.getByRole('button', { name: d, exact: true }).click();
    await dialog.getByRole('button', { name: 'دخول' }).click();
    await expect(page.getByRole('navigation').locator('xpath=..').getByText(cash.user.full_name_ar).first()).toBeVisible();
    await shot('day-2-cashier-switched-ar');
    const cashToken = await token();
    expect(cashToken).not.toBe(smToken);
    const dbg = await request.get('/api/auth/me', { headers: bearer(cashToken) });
    console.log('ME', dbg.status(), (await dbg.text()).slice(0, 200), 'LS', (await page.evaluate(() => Object.keys(localStorage))).join(','));

    // 3. a cash sale stamped with the cashier's session
    const meta = await (await request.get('/api/medicines?limit=50', { headers: bearer(cashToken) })).json();
    expect(Array.isArray(meta), JSON.stringify(meta).slice(0, 300)).toBeTruthy();
    const med = meta.find((m: any) => !m.requires_prescription && m.available_quantity > 5);
    const sale = await request.post('/api/sales', { headers: bearer(cashToken), data: { branch_id: cash.user.branch_id, items: [{ medicine_id: med.id, quantity: 1, unit: 'box' }], payment_method: 'cash', amount_paid: 100000 } });
    expect(sale.ok(), await sale.text()).toBeTruthy();
    const saleBody = await sale.json();
    const cashMe = await (await request.get('/api/sessions/current', { headers: bearer(cashToken) })).json();
    expect(saleBody.session_id).toBeTruthy();
    expect(saleBody.session_id).toBe(cashMe.me.id);

    // 4. back to the shift manager (he handles the drawer, so his password is needed), then a drawer expense by the owner
    const back = await request.post('/api/auth/switch', { headers: bearer(cashToken), data: { user_id: smUser.id, password: 'shift123' } });
    expect(back.ok(), await back.text()).toBeTruthy();
    const backBody = await back.json();
    await page.evaluate((t) => localStorage.setItem('pharmacore_token', t), backBody.access_token);
    const exp = await request.post('/api/finance/expenses', { headers: A, data: { branch_id: cash.user.branch_id, category: 'other', description: 'e2e cleaning', amount: 20, payment_method: 'cash' } });
    expect(exp.ok(), await exp.text()).toBeTruthy();

    // 5. close the shift counting blind: the count comes from the owner's expected figure
    const cur = await (await request.get('/api/shifts/current', { headers: A })).json();
    const expected = cur.shift.figures.expected_cash;
    expect(expected).toBeCloseTo(500 + saleBody.total_amount - 20, 2);
    await page.reload();
    await page.getByRole('navigation').getByText('الشفت والدرج').click();
    await expect(page.getByText('الشفت مفتوح')).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText('الكاش المتوقع')).toHaveCount(0); // blind for the shift manager
    page.on('dialog', (d) => d.accept());
    await page.getByLabel('الكاش المعدود (ج.م)').last().fill(String(expected));
    await page.getByRole('button', { name: 'قفل الشفت' }).click();
    await expect(page.getByTestId('close-summary')).toContainText(phar.user.full_name_ar, { timeout: 15_000 });
    await shot('day-3-shift-closed-ar');

    // 6. sessions and payroll export
    const sess = await (await request.get('/api/sessions', { headers: A })).json();
    const mine = (id: number) => sess.sessions.filter((s: any) => s.user_id === id);
    expect(mine(phar.user.id).some((s: any) => s.end_reason === 'shift_close')).toBeTruthy();
    expect(mine(cash.user.id).some((s: any) => ['switch', 'shift_close'].includes(s.end_reason))).toBeTruthy();
    for (const fmt of ['xlsx', 'pdf']) {
      const ex = await request.get(`/api/reports/export?report_type=attendance&fmt=${fmt}&lang=ar`, { headers: A });
      expect(ex.ok(), `${fmt} export`).toBeTruthy();
      expect((await ex.body()).length).toBeGreaterThan(1000);
    }
    await page.getByRole('navigation').getByText('ساعات عملي').click();
    await expect(page.getByRole('navigation')).toBeVisible();
    await shot('day-4-my-hours-ar');
  } finally {
    await setMode('false');
  }
});
