import { test, expect } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

/**
 * First-customer onboarding path in Arabic on an EMPTY database (no demo data):
 * wizard (3 steps) -> owner dashboard -> add two employees with roles -> open the first shift with opening cash.
 * Takes one screenshot per step into E2E_SHOTS_DIR (default test-results/onboarding).
 * Needs a backend started with PHARMACORE_DEMO_DATA=0 on a fresh database; skips otherwise.
 */
const SHOTS = process.env.E2E_SHOTS_DIR || 'test-results/onboarding';

test('fresh pharmacy: wizard, employees with roles, opening cash, all in Arabic', async ({ page, request }) => {
  const state = await (await request.get('/api/setup/state')).json().catch(() => null);
  test.skip(!state || state.needs_setup !== true, 'needs an empty database (backend with PHARMACORE_DEMO_DATA=0)');
  expect(state.demo_mode).toBe(false);
  fs.mkdirSync(SHOTS, { recursive: true });
  const shot = (name: string) => page.screenshot({ path: path.join(SHOTS, `${name}.png`) });

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');

  // step 1: pharmacy and branch
  await expect(page.getByText('إعداد الصيدلية لأول مرة')).toBeVisible({ timeout: 30_000 });
  await page.getByPlaceholder('اسم الصيدلية بالعربي').fill('صيدلية النور');
  await page.getByPlaceholder('اسم الصيدلية بالإنجليزي').fill('Al Nour Pharmacy');
  await page.getByPlaceholder('اسم الفرع الأول بالعربي').fill('الفرع الرئيسي');
  await page.getByPlaceholder('اسم الفرع الأول بالإنجليزي').fill('Main Branch');
  await shot('01-wizard-pharmacy');
  await page.getByRole('button', { name: 'التالي' }).click();

  // step 2: owner account
  await page.getByPlaceholder('اسم المستخدم').fill('owner.nour');
  await page.getByPlaceholder('اسم المالك بالعربي').fill('أحمد النور');
  await page.getByPlaceholder('اسم المالك بالإنجليزي').fill('Ahmed Nour');
  await page.getByLabel('كلمة المرور (8 حروف على الأقل)').fill('Nour-owner-2026');
  await shot('02-wizard-owner');
  await page.getByRole('button', { name: 'التالي' }).click();

  // step 3: currency, tax, hours
  await expect(page.getByPlaceholder('العملة (مثال EGP)')).toHaveValue('EGP');
  await page.getByPlaceholder('ساعات العمل (اختياري، مثال: 9ص - 11م)').fill('9ص - 11م');
  await shot('03-wizard-settings');
  await page.getByRole('button', { name: 'ابدأ الشغل' }).click();

  // signed in on the owner dashboard with the "start here" card
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId('owner-kpi')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId('first-steps')).toBeVisible();
  await shot('04-owner-dashboard-first-steps');

  // employees page: add a pharmacist and an assistant
  await page.getByRole('navigation').getByText('الموظفون والورديات', { exact: true }).click();
  const staff = [
    { username: 'sara.pharm', en: 'Sara Ali', ar: 'سارة علي', role: 'pharmacist', shot: '05-employee-pharmacist' },
    { username: 'omar.assist', en: 'Omar Hassan', ar: 'عمر حسن', role: 'assistant', shot: '06-employee-assistant' },
  ];
  for (const s of staff) {
    await page.getByRole('button', { name: 'إضافة موظف' }).click();
    await page.getByLabel('اسم المستخدم').fill(s.username);
    await page.getByLabel('كلمة المرور', { exact: true }).fill('Staff-pass-2026');
    await page.getByLabel('الاسم بالكامل (EN)').fill(s.en);
    await page.getByLabel('الاسم بالكامل (AR)').fill(s.ar);
    await page.getByLabel('الدور').selectOption(s.role);
    await page.getByLabel('المرتب الشهري (ج.م)').fill('6000');
    await shot(s.shot);
    await page.getByRole('button', { name: 'إنشاء الحساب' }).click();
    await expect(page.getByText(s.ar).first()).toBeVisible({ timeout: 15_000 });
  }
  await shot('07-employees-list');

  // shifts page: open the first shift with opening cash
  await page.getByRole('navigation').getByText('الشفت والدرج', { exact: true }).click();
  await expect(page.getByText('مفيش شفت مفتوح')).toBeVisible({ timeout: 15_000 });
  await page.getByLabel('الكاش في الدرج عند الفتح (ج.م)').fill('500');
  await shot('08-shift-opening-cash');
  await page.getByRole('button', { name: 'فتح الشفت' }).click();
  await expect(page.getByText('تم فتح الشفت')).toBeVisible({ timeout: 15_000 });
  await shot('09-shift-open');

  // the server agrees: roles, branch and opening cash are what the owner typed
  const login = await request.post('/api/auth/login', { data: { username: 'owner.nour', password: 'Nour-owner-2026' } });
  const token = (await login.json()).access_token;
  const auth = { Authorization: `Bearer ${token}` };
  const users = await (await request.get('/api/users', { headers: auth })).json();
  const byName = Object.fromEntries(users.map((u: any) => [u.username, u]));
  expect(byName['owner.nour'].role).toBe('admin');
  expect(byName['sara.pharm'].role).toBe('pharmacist');
  expect(byName['omar.assist'].role).toBe('assistant');
  const branches = new Set(users.map((u: any) => u.branch_id));
  expect(branches.size).toBe(1);
  const cur = await (await request.get('/api/shifts/current', { headers: auth })).json();
  expect(Number(cur.shift.opening_cash)).toBe(500);

  // an employee cannot use owner-only screens
  const emp = await request.post('/api/auth/login', { data: { username: 'omar.assist', password: 'Staff-pass-2026' } });
  const eh = { Authorization: `Bearer ${(await emp.json()).access_token}` };
  expect((await request.get('/api/admin/data-integrity', { headers: eh })).status()).toBe(403);
  expect((await request.post('/api/users', { headers: eh, data: { username: 'x.y', password: 'Abcdefgh1234', full_name_en: 'X', full_name_ar: 'س', role: 'admin', branch_id: byName['owner.nour'].branch_id } })).status()).toBe(403);
});
