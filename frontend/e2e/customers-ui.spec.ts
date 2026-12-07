import { test, expect, Page } from '@playwright/test';

// Customers & Patients page UI contract: list, search, add-customer validation,
// purchase history, debt account statement + payment guard, insurance policies
// validation, refill radar. Covered in English and Arabic, light and dark, at
// desktop (1366) and mobile (390) widths.

async function login(page: Page, lang: 'en' | 'ar', theme: 'light' | 'dark' = 'light') {
  await page.addInitScript(([l, th]) => {
    localStorage.setItem('pharmacore_lang', l);
    localStorage.setItem('pharmacore_theme', th);
  }, [lang, theme]);
  await page.goto('/');
  if (lang === 'ar') {
    await page.getByLabel('اسم المستخدم').fill('admin');
    await page.getByLabel('كلمة المرور', { exact: true }).fill('admin123');
    await page.getByRole('button', { name: 'دخول' }).click();
  } else {
    await page.locator('input[type="text"]').first().fill('admin');
    await page.locator('input[type="password"]').first().fill('admin123');
    await page.locator('button[type="submit"]').first().click();
  }
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

async function openCustomers(page: Page, lang: 'en' | 'ar') {
  const label = lang === 'ar' ? 'العملاء والمرضى' : 'Customers & Patients';
  const nav = page.getByRole('navigation');
  const item = nav.getByText(label, { exact: true });
  if ((page.viewportSize()?.width ?? 1366) < 1024) {
    await page.getByLabel(lang === 'ar' ? 'فتح القائمة' : 'Open menu').click();
  }
  await item.click();
  await expect(
    page.getByPlaceholder(lang === 'ar' ? /بحث بكود العميل/ : /Search by code/)
  ).toBeVisible({ timeout: 15_000 });
}

// The demo seed carries debtors of its own, but a test must not borrow the demo's data to prove a debt is shown:
// this creates a customer and puts a real debt on the card through the same API the till uses (a credit sale),
// the way the controlled-register spec makes its own movement. The name carries a stamp so a second run never
// reads the first run's card.
async function seedDebtor(page: Page): Promise<string> {
  const name = `UI Debtor ${Date.now() % 100000}`;
  const token = (await (await page.request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json()).access_token;
  const headers = { Authorization: `Bearer ${token}` };
  const stamp = String(Date.now() % 100000);
  const cust = await (await page.request.post('/api/customers', {
    headers,
    data: { name_en: name, name_ar: name, phone: `011${stamp.padStart(8, '0')}`.slice(0, 11), address: '5 Tahrir St, Ismailia' },
  })).json();
  const meds = await (await page.request.get('/api/medicines?limit=1', { headers })).json();
  const list = Array.isArray(meds) ? meds : meds.items || [];
  const med = list[0];
  const branchId = med?.branch_id ?? 1;
  await page.request.post('/api/shifts/open', { headers, data: { branch_id: branchId, opening_cash: 0 } });
  await page.request.post('/api/sales', {
    headers,
    data: { branch_id: branchId, payment_method: 'credit', customer_id: cust?.id, amount_paid: 0, items: [{ medicine_id: med?.id, quantity: 1 }] },
  });
  return name;
}

// A customer with nothing on their card: the second half of the statement test needs one that owes nothing, and
// taking it from the seed - or from another test's leftovers - is what made this file order-dependent.
async function seedCustomer(page: Page): Promise<string> {
  const name = `UI Clear ${Date.now() % 100000}`;
  const token = (await (await page.request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } })).json()).access_token;
  const headers = { Authorization: `Bearer ${token}` };
  const stamp = String((Date.now() + 7) % 100000);
  await page.request.post('/api/customers', {
    headers,
    data: { name_en: name, name_ar: name, phone: `012${stamp.padStart(8, '0')}`.slice(0, 11), address: '5 Tahrir St, Ismailia' },
  });
  return name;
}

test.use({ viewport: { width: 1366, height: 768 } });

test('customer list renders with loyalty, debt and clinical profile in English', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  await expect(page.getByRole('button', { name: 'Add Customer', exact: true })).toBeVisible();
  const card = page.locator('.grid > div', { hasText: 'Hassan El-Shazly' });
  await expect(card).toBeVisible({ timeout: 15_000 });
  await expect(card.getByText(/pts/)).toBeVisible();
  await expect(card.getByText('Clinical Profile (Role-Protected)')).toBeVisible();
  await expect(card.getByRole('button', { name: 'History', exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Account', exact: true })).toBeVisible();
  await expect(card.getByRole('button', { name: 'Insurance', exact: true })).toBeVisible();
  // the debt badge, on a card this test created rather than on the demo's own debtor
  const debtorName = await seedDebtor(page);
  await page.reload();
  await openCustomers(page, 'en');
  const debtorCard = page.locator('.grid > div', { hasText: debtorName });
  await expect(debtorCard.getByText(/Debt:/)).toBeVisible({ timeout: 15_000 });
});

test('search filters customers and shows the no-match empty state', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  const search = page.getByPlaceholder(/Search by code/);
  await search.fill('Hassan');
  await expect(page.locator('.grid > div', { hasText: 'Hassan El-Shazly' })).toBeVisible({ timeout: 10_000 });
  await expect(page.locator('.grid > div', { hasText: 'Mostafa Kamel' })).toHaveCount(0);
  await search.fill('zzz-no-match-123');
  await expect(page.getByText('No customers match your search.')).toBeVisible({ timeout: 10_000 });
});

test('add customer: required fields block an empty submit, save adds a card', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  await page.getByRole('button', { name: 'Add Customer', exact: true }).click();
  const save = page.getByRole('button', { name: 'Save Customer', exact: true });
  await expect(save).toBeVisible();
  await save.click();
  // HTML5 required validation: the dialog must stay open
  await expect(save).toBeVisible();
  const stamp = Date.now() % 100000;
  const dialog = page.locator('.fixed.inset-0').last();
  await dialog.locator('input').nth(0).fill(`UI Spec Customer ${stamp}`);
  await dialog.locator('input').nth(1).fill(`010${String(stamp).padStart(8, '0')}`.slice(0, 11));
  await dialog.locator('input').nth(2).fill('5 Tahrir St, Ismailia');
  await save.click();
  await expect(page.getByText('Customer added')).toBeVisible({ timeout: 10_000 });
  await expect(page.locator('.grid > div', { hasText: `UI Spec Customer ${stamp}` })).toBeVisible({ timeout: 10_000 });
});

test('purchase history modal opens, lists invoices and closes', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  const card = page.locator('.grid > div', { hasText: 'Hassan El-Shazly' });
  await card.getByRole('button', { name: 'History', exact: true }).click();
  await expect(page.getByText(/Hassan El-Shazly — Purchases/)).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText(/INV-/).first()).toBeVisible({ timeout: 10_000 });
  await page.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(page.getByText(/Hassan El-Shazly — Purchases/)).toHaveCount(0);
});

test('account statement: overpay is rejected, payment form hidden when no debt', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  // the debt this test put on a card of its own, not the demo's
  const name = await seedDebtor(page);
  await page.reload();
  await openCustomers(page, 'en');
  const debtor = page.locator('.grid > div', { hasText: name });
  await debtor.getByRole('button', { name: 'Account', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Customer account' });
  await expect(dialog).toBeVisible({ timeout: 10_000 });
  await expect(dialog.getByText('Owes now')).toBeVisible({ timeout: 10_000 });
  await dialog.getByLabel('Amount received').fill('999999');
  await dialog.getByRole('button', { name: 'Take payment', exact: true }).click();
  await expect(page.getByText('That is more than the customer owes.')).toBeVisible({ timeout: 10_000 });
  await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  // a customer of this test's own with nothing on their card: no payment form
  const clearName = await seedCustomer(page);
  await page.reload();
  await openCustomers(page, 'en');
  await page.getByPlaceholder(/Search by code/).fill(clearName);
  const fresh = page.locator('.grid > div', { hasText: clearName }).first();
  await expect(fresh).toBeVisible({ timeout: 10_000 });
  await fresh.getByRole('button', { name: 'Account', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Customer account' })).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole('button', { name: 'Take payment', exact: true })).toHaveCount(0);
});

test('insurance policies: saving without a company is rejected', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  const card = page.locator('.grid > div', { hasText: 'Hassan El-Shazly' });
  await card.getByRole('button', { name: 'Insurance', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Insurance policies' });
  await expect(dialog).toBeVisible({ timeout: 10_000 });
  await dialog.getByRole('button', { name: 'Add policy', exact: true }).click();
  await expect(page.getByText('Choose the company.')).toBeVisible({ timeout: 10_000 });
});

test('refill radar: window switch reloads due chronic patients', async ({ page }) => {
  await login(page, 'en');
  await openCustomers(page, 'en');
  const panel = page.getByTestId('refill-radar-panel');
  await panel.scrollIntoViewIfNeeded();
  await expect(panel.getByText('Chronic Patient Refill Radar')).toBeVisible();
  await panel.getByLabel('Refill window').selectOption('30');
  await expect(panel.getByText(/In \d+d|overdue|No chronic patients due/).first()).toBeVisible({ timeout: 10_000 });
});

test('Arabic RTL dark mode renders the page and the add modal', async ({ page }) => {
  await login(page, 'ar', 'dark');
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
  await expect(page.locator('html')).toHaveClass(/dark/);
  await openCustomers(page, 'ar');
  await expect(page.getByRole('button', { name: 'عميل جديد', exact: true })).toBeVisible();
  await expect(page.getByText('البيانات الصحية (محمية بالصلاحيات)').first()).toBeVisible({ timeout: 15_000 });
  await page.getByRole('button', { name: 'عميل جديد', exact: true }).click();
  await expect(page.getByRole('button', { name: 'حفظ العميل', exact: true })).toBeVisible();
  await expect(page.getByPlaceholder('اسم العميل (بالعربي) *')).toBeVisible();
});

test('mobile 390px: hamburger opens the sidebar and cards stack in one column', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, 'en');
  await openCustomers(page, 'en');
  const cards = page.locator('.grid > div', { has: page.getByRole('button', { name: 'History', exact: true }) });
  await expect(cards.first()).toBeVisible({ timeout: 15_000 });
  const box1 = await cards.nth(0).boundingBox();
  const box2 = await cards.nth(1).boundingBox();
  // one column: the second card sits below the first at the same x
  expect(box1 && box2 && box2.y > box1.y + box1.height - 1 && Math.abs(box2.x - box1.x) < 2).toBeTruthy();
});
