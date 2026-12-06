import { test, expect, Page } from '@playwright/test';

// Arabic is the product default locale (#289). helpers.login() pins English for the
// legacy specs; this spec logs in inline and covers the core owner flow in Arabic RTL.

async function loginAr(page: Page, username: string, password: string) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.getByLabel('اسم المستخدم').fill(username);
  // exact: 'إظهار/إخفاء كلمة المرور' toggle would otherwise match too
  await page.getByLabel('كلمة المرور', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'دخول' }).click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

function navAr(page: Page, label: string) {
  return page.getByRole('navigation').getByText(label, { exact: true });
}

test('Arabic login renders RTL with Arabic labels', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
  await expect(page.getByLabel('اسم المستخدم')).toBeVisible();
  await expect(page.getByRole('button', { name: 'دخول' })).toBeVisible();

  await loginAr(page, 'admin', 'admin123');
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
  await expect(navAr(page, 'ملخص المالك')).toBeVisible();
  await expect(navAr(page, 'الشفت والدرج')).toBeVisible();
});

test('open and close a shift in Arabic', async ({ page }) => {
  page.on('dialog', (d) => d.accept()); // قفل الشفت يطلب تأكيد window.confirm
  await loginAr(page, 'admin', 'admin123');
  await navAr(page, 'الشفت والدرج').click();

  const openBtn = page.getByRole('button', { name: 'فتح الشفت' });
  const closeBtn = page.getByRole('button', { name: 'قفل الشفت', exact: true });
  await expect(openBtn.or(closeBtn).first()).toBeVisible({ timeout: 15_000 });
  if (await openBtn.isVisible().catch(() => false)) {
    await page.locator('label', { hasText: 'الكاش في الدرج عند الفتح' }).locator('input').fill('100');
    await openBtn.click();
    await expect(page.getByText('تم فتح الشفت')).toBeVisible({ timeout: 15_000 });
  }

  // قفل بنفس المبلغ عشان مفيش عجز يطلب سبب
  await page.locator('label', { hasText: 'الكاش المعدود' }).locator('input').fill('100');
  await closeBtn.click();

  // the banner, not a text locator: the toast and the banner carried the same sentence and matched together
  await expect(page.getByTestId('close-summary')).toContainText(/تم قفل الشفت/, { timeout: 15_000 });
  await expect(page.getByText('مفيش شفت مفتوح')).toBeVisible({ timeout: 15_000 });
});

test('owner digest renders in Arabic', async ({ page }) => {
  await loginAr(page, 'admin', 'admin123');
  await navAr(page, 'ملخص المالك').click();
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
  await expect(page.getByText('المبيعات').first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('فرق الدرج').first()).toBeVisible();
});

test('payroll export buttons download Arabic files', async ({ page }) => {
  await loginAr(page, 'admin', 'admin123');
  await navAr(page, 'ساعات عملي').click();
  await expect(page.getByRole('button', { name: 'قسائم المرتب (PDF)' })).toBeVisible({ timeout: 15_000 });

  const [xlsx] = await Promise.all([
    page.waitForEvent('download', { timeout: 30_000 }),
    page.getByRole('button', { name: 'كشف المرتبات (Excel)' }).click(),
  ]);
  expect(xlsx.suggestedFilename()).toMatch(/payroll-\d{4}-\d{2}\.xlsx/);

  const [pdf] = await Promise.all([
    page.waitForEvent('download', { timeout: 30_000 }),
    page.getByRole('button', { name: 'قسائم المرتب (PDF)' }).click(),
  ]);
  expect(pdf.suggestedFilename()).toMatch(/payslips?-\d{4}-\d{2}\.pdf/);
});

test('owner ledger shows a balanced trial balance in Arabic', async ({ page }) => {
  await loginAr(page, 'admin', 'admin123');
  await navAr(page, 'دفتر الأستاذ').click();
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
  await expect(page.getByRole('heading', { name: 'دفتر الأستاذ' })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole('tab', { name: 'ميزان المراجعة' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText(/متزن|مفيش قيود في الفترة دي/).first()).toBeVisible({ timeout: 15_000 });
  await page.getByRole('tab', { name: 'دليل الحسابات' }).click();
  await expect(page.getByText('الخزنة').first()).toBeVisible();
});
