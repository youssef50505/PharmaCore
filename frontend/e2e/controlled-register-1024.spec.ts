import { test, expect, Page } from '@playwright/test';

/**
 * The controlled register at 1024, Arabic RTL.
 *
 * At 1024 the sidebar appears (the lg breakpoint) and leaves the page 718px, while nine columns carrying a real
 * dispensing row (a 14-digit patient national id and a prescriber licence among them) need more. The table then sat
 * 46px wider than its own box: the prescription and prescriber columns, the ones the page is opened for, were behind
 * a horizontal scroll with no visible affordance, so they read as clipped. The seeder's rows are short, which is why
 * it only showed with a dispensing row in the register.
 *
 * The row is served by the test, not seeded: the layout is what is under test and a fixed row keeps the width the
 * same on every run.
 */
const DISPENSING_ROW = {
  movement_id: 9001, at: '2026-12-05T10:15:00', medicine_id: 1,
  medicine_name_en: 'Morphine sulphate 10mg/ml injection', medicine_name_ar: 'مورفين سولفات ١٠ مجم/مل أمبول وريدى',
  controlled_class: 'narcotic', branch_id: 1, kind: 'sale', quantity_change: -2, unit: 'tablet', balance_after: 18,
  reference_type: 'sale', reason: null,
  prescription_no: 'RX-2026-000145', patient_name: 'محمد عبد الرحمن السيد إبراهيم',
  patient_national_id: '29812150101234', prescriber_name: 'د. أحمد مصطفى كامل عبد العزيز',
  prescriber_license: 'LIC-448291', missing_prescription: false,
};

test.use({ channel: 'chrome' });

async function openRegister(page: Page) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.getByRole('button', { name: /دخول|Sign In/ }).click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.route('**/api/controlled/register**', (route) =>
    route.fulfill({ json: { entries: [DISPENSING_ROW], total: 1, unknown_unit_rows: 0 } }));
  await page.getByRole('navigation').getByText('سجل المخدرة', { exact: true }).click();
  await expect(page.locator('table')).toBeVisible({ timeout: 15_000 });
}

const measure = (page: Page) => page.evaluate(() => {
  const table = document.querySelector('table') as HTMLElement;
  const wrap = table.parentElement as HTMLElement;
  return {
    viewport: window.innerWidth,
    wrapClient: wrap.clientWidth,
    wrapScroll: wrap.scrollWidth,
    tableRight: Math.round(table.getBoundingClientRect().right),
    docScroll: document.documentElement.scrollWidth,
    docClient: document.documentElement.clientWidth,
  };
});

test('the register fits its box at 1024 with a dispensing row, so no column hides behind a scroll', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openRegister(page);
  const m = await measure(page);
  expect(m.wrapScroll, `table needs ${m.wrapScroll}px in a ${m.wrapClient}px box at ${m.viewport}`).toBeLessThanOrEqual(m.wrapClient + 1);
  expect(m.tableRight).toBeLessThanOrEqual(m.viewport + 1);
  expect(m.docScroll).toBeLessThanOrEqual(m.docClient + 1);
});

test('the register still fits at 1366, where it always did', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openRegister(page);
  const m = await measure(page);
  expect(m.wrapScroll).toBeLessThanOrEqual(m.wrapClient + 1);
  expect(m.docScroll).toBeLessThanOrEqual(m.docClient + 1);
});
