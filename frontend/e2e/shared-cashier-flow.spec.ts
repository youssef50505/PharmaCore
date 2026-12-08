import { expect, test } from '@playwright/test';
import { openMedicineSearch, searchResults } from './posSearch';
import { cashierMedicineNamesOrFail } from './helpers';

const shot = (name: string) => (process.env.SHOT_DIR ? { path: `${process.env.SHOT_DIR}/${name}.png` } : {});

// One shared computer, one shift: cashier sells, switches to the assistant who sells, the owner closes the shift.
// Every invoice must carry the work session of the person who rang it up.
test('cashier flow on a shared device: sell, switch, sell, close shift', async ({ page, request }) => {
  const login = async (username: string, password: string) =>
    (await (await request.post('/api/auth/login', { data: { username, password } })).json()) as any;
  const bearer = (t: string) => ({ Authorization: `Bearer ${t}` });

  const adm = await login('admin', 'admin123');
  const owner = bearer(adm.access_token);
  const setMode = (v: string) => request.put('/api/settings', { headers: owner, data: { settings: { shared_device_mode: v } } });
  try {
    await setMode('true');
    // PINs for the two staff members (switching needs a credential in shared mode)
    const cashApi = await login('cashier', 'cash123');
    const assApi = await login('assistant', 'assist123');
    expect((await request.put('/api/auth/pin', { headers: bearer(cashApi.access_token), data: { current_password: 'cash123', pin: '4821' } })).ok()).toBeTruthy();
    expect((await request.put('/api/auth/pin', { headers: bearer(assApi.access_token), data: { current_password: 'assist123', pin: '7316' } })).ok()).toBeTruthy();
    const A = cashApi.user, B = assApi.user;

    // the owner opens the shift for both of them
    const branchId = A.branch_id;
    const opened = await request.post('/api/shifts/open', { headers: owner, data: { branch_id: branchId, opening_cash: 500, member_ids: [A.id, B.id] } });
    expect(opened.ok()).toBeTruthy();
    const shift = await opened.json();

    const [tillName] = await cashierMedicineNamesOrFail(request, adm.user.branch_id, owner);

    const sellOne = async () => {
      // the previous sale toast must be gone, or we would read the old invoice number
      await expect(page.getByText(/تم إصدار الفاتورة INV-/)).toHaveCount(0, { timeout: 15_000 });
      await page.getByRole('navigation').getByText('نقطة البيع (الكاشير)', { exact: true }).click();
      const dialog = await openMedicineSearch(page, tillName, (p) => p.getByRole('button', { name: /بحث F2/ }).click());
      const firstResult = searchResults(dialog).first();
      await expect(firstResult).toBeVisible();  // search is debounced: wait for the result, not for a fixed time
      await firstResult.click();
      await expect(page.getByText('أصناف الفاتورة (١)')).toBeVisible();
      await page.keyboard.press('Escape');
      await page.keyboard.press('F9');
      const toast = page.getByText(/تم إصدار الفاتورة INV-/).first();
      await expect(toast).toBeVisible({ timeout: 15_000 });
      return ((await toast.textContent()) || '').match(/INV-[\w-]+/)![0];
    };

    // A signs in on the shared computer and sells
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
    await page.goto('/');
    await page.locator('input[type="text"]').first().fill('cashier');
    await page.locator('input[type="password"]').first().fill('cash123');
    await page.locator('form button[type="submit"]').click();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    const nudge = page.getByRole('button', { name: 'بعدين' });
    if (await nudge.isVisible({ timeout: 3000 }).catch(() => false)) await nudge.click();
    const invA = await sellOne();
    await expect(page.getByTestId('who-is-on')).toContainText(A.full_name_ar);
    await page.screenshot(shot('cashier-flow-1-A-sold-ar'));
    await page.locator('button:visible:has(svg.lucide-x)').first().click();
    await expect(page.getByText('إيصال البيع')).toHaveCount(0);

    // switch to B with a PIN, no full logout
    await page.getByLabel('تبديل المستخدم').first().click();
    const dialog = page.getByRole('dialog');
    await dialog.getByText(B.full_name_ar).click();
    for (const d of ['7', '3', '1', '6']) await dialog.getByRole('button', { name: d, exact: true }).click();
    await dialog.getByRole('button', { name: 'دخول' }).click();
    await expect(page.getByRole('navigation').locator('xpath=..').getByText(B.full_name_ar).first()).toBeVisible();
    const invB = await sellOne();
    const chip = page.getByTestId('who-is-on');
    await expect(chip).toContainText(B.full_name_ar);
    await page.screenshot(shot('cashier-flow-2-B-sold-ar'));
    await page.locator('button:visible:has(svg.lucide-x)').first().click();
    await expect(page.getByText('إيصال البيع')).toHaveCount(0);

    // attribution: each invoice carries the session of the person who sold it
    const sales = (await (await request.get('/api/sales?limit=20', { headers: owner })).json()) as any[];
    const sess = ((await (await request.get('/api/sessions', { headers: owner })).json()) as any).sessions as any[];
    const mine = (uid: number) => sess.filter((s) => s.user_id === uid).map((s) => s.id);
    const aSales = sales.filter((s) => s.invoice_number === invA), bSales = sales.filter((s) => s.invoice_number === invB);
    expect(aSales.length).toBe(1);
    expect(bSales.length).toBe(1);
    expect(aSales[0].cashier_id ?? aSales[0].cashier?.id).toBe(A.id);
    expect(bSales[0].cashier_id ?? bSales[0].cashier?.id).toBe(B.id);
    expect(mine(A.id)).toContain(aSales[0].session_id);
    expect(mine(B.id)).toContain(bSales[0].session_id);
    expect(aSales[0].session_id).not.toBe(bSales[0].session_id);

    // the owner closes the shift; the drawer count is theirs, the slip lists both invoices
    const fig = await (await request.get('/api/shifts/current', { headers: owner })).json();
    const expected = fig.shift.expected_cash ?? fig.shift.figures?.expected_cash;
    const closed = await request.post(`/api/shifts/${shift.id}/close`, { headers: owner, data: { counted_cash: expected ?? 500, difference_reason: '', notes: 'e2e' } });
    expect(closed.ok()).toBeTruthy();
    const slip = (await closed.json()).slip;
    expect(slip.invoices).toBeGreaterThanOrEqual(2);

    // the other members' work sessions ended with the shift; who-is-on no longer lists them
    await page.evaluate(() => window.dispatchEvent(new Event('pharmacore:sessions-changed')));
    const after = ((await (await request.get('/api/sessions', { headers: owner })).json()) as any).sessions as any[];
    expect(after.find((s) => s.id === aSales[0].session_id).status).not.toBe('open');
    await page.reload();
    await expect(page.locator('input[type="password"]').first()).toBeVisible({ timeout: 15_000 }); // B's work day ended with the shift
    await page.screenshot(shot('cashier-flow-3-after-close-ar'));
  } finally {
    await setMode('false');
  }
});
