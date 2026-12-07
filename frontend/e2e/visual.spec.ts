import { test, expect, Page, Locator } from '@playwright/test';

// Visual regression baselines for the key owner pages, Arabic RTL, mobile + desktop.
// Compared in verify.sh; update baselines with:
//   npx playwright test e2e/visual.spec.ts --update-snapshots
// Baselines are environment-specific (fonts): regenerate if the runner changes.

const SHOT = { maxDiffPixelRatio: 0.02, animations: 'disabled' as const, caret: 'hide' as const };
const VIEWPORTS = [
  { name: 'mobile', width: 390, height: 844 },
  { name: 'desktop', width: 1280, height: 800 },
];

async function loginAr(page: Page) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/');
  await page.getByLabel('اسم المستخدم').fill('admin');
  await page.getByLabel('كلمة المرور', { exact: true }).fill('admin123');
  await page.getByRole('button', { name: 'دخول' }).click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

// The "since hh:mm" lines carry the moment the demo database was created. Masking them is not enough:
// the text width changes with the hour (it wraps differently), which moves the whole layout. Pin the
// clock text itself to a fixed value so the layout is the same on every run.
async function pinClockTimes(page: Page) {
  await page.evaluate(() => {
    const walker = document.createTreeWalker(document.querySelector('#main-content') ?? document.body, NodeFilter.SHOW_TEXT);
    const re = /[\d\u0660-\u0669]{1,2}:[\d\u0660-\u0669]{2}(\s*[\u0635\u0645])?/g;
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.nodeValue && re.test(n.nodeValue)) n.nodeValue = n.nodeValue.replace(re, '\u0660\u0660:\u0660\u0660 \u0635');
      re.lastIndex = 0;
    }
  });
}

// The two status panels on the security page are masked, but their height still moves everything below them:
// the first-day checklist gains or loses a step with the demo data, so on mobile it is 451px with the seed in #2200 and was
// 467px when the baseline was captured, the mask boundary lands on a different row, and the last 65px
// of the screen differ (#2200). Pinning each panel to the height its baseline was captured with keeps the page
// below them on the same row whatever the seed contains, so a seed change can no longer move the baseline.
const SECURITY_PANEL_HEIGHTS: Record<number, [number, number]> = {
  // viewport width -> [first-day checklist, system health]
  390: [467, 707],
  1280: [384, 288],
};

async function pinSecurityPanels(page: Page) {
  const sizes = SECURITY_PANEL_HEIGHTS[page.viewportSize()?.width ?? 0];
  if (!sizes) return;
  await page.evaluate(([firstDay, health]) => {
    const pin = (sel: string, height: number) => {
      const el = document.querySelector(sel) as HTMLElement | null;
      if (el) {
        el.style.height = `${height}px`;
        el.style.overflow = 'hidden';
      }
    };
    pin('[data-testid="first-day"]', firstDay);
    pin('[data-testid="system-health"]', health);
  }, sizes);
}

// volatile regions masked per page: toasts everywhere; the audit log table on
// security (every login appends a row); the current-month input on hours/payroll
const PAGES: { id: string; nav: string | null; mask: (page: Page) => Locator[]; prepare?: (page: Page) => Promise<void> }[] = [
  // dashboard: seed sales are dated relative to today, so amounts, percentages,
  // the 7-day chart and its date range move daily -> mask them, compare layout/chrome.
  // The invoice counts move with the hour the demo database was created (the seed writes today's sales
  // for the hours already past), so "N فواتير • متوسط" is masked too: a snapshot that depends on the hour
  // of the run breaks CI at random and teaches everyone to refresh baselines without looking.
  // The "start here" checklist is masked for the same reason: which of its five steps are ticked depends on
  // today's shift and sales, so its rows change with the hour as well.
  { id: 'dashboard', nav: 'لوحة التحكم', mask: (p) => [p.locator('.chart-wrap'), p.getByText(/ج\.م/), p.getByText(/[+-]?[\d.,\u0660-\u0669\u066b]+[%\u066a]/), p.getByText(/فواتير|فاتورة/), p.getByTestId('first-steps'), p.getByTestId('kpi-trend').locator('svg'), p.getByTestId('kpi-trend').getByText('→'), p.getByTestId('kpi-top-staff')] },
  { id: 'shifts', nav: 'الشفت والدرج', mask: () => [] },
  // hours/payroll: the demo seed stamps every attendance row with the moment the database was
  // created (check_in=now), so the clock cells and the "since hh:mm" lines of the who-is-working list differ
  // on every run -> mask them and the month input
  { id: 'hours-payroll', nav: 'ساعات عملي', mask: (p) => [p.locator('input[type="month"]'), p.locator('table td.font-mono'), p.getByText(/من\s+[\d\u0660-\u0669]{1,2}:[\d\u0660-\u0669]{2}/)], prepare: pinClockTimes },
  { id: 'security', nav: 'الأمان والنسخ الاحتياطي', mask: (p) => [p.locator('table'), p.getByTestId('first-day'), p.getByTestId('system-health')], prepare: pinSecurityPanels },
  { id: 'employees', nav: 'الموظفون والورديات', mask: () => [] },
  { id: 'branches', nav: 'إدارة الفروع', mask: () => [] },
  // finance/reports: seed money movements are dated relative to today -> mask amounts,
  // percentages, charts and date widgets, compare layout/chrome
  { id: 'finance', nav: 'الإدارة المالية', mask: (p) => [p.getByText(/ج\.م/), p.locator('input[type="date"]')] },
  { id: 'reports', nav: 'التقارير والتحليلات', mask: (p) => [p.locator('.chart-wrap'), p.getByText(/ج\.م/), p.getByText(/[+-]?[\d.,\u0660-\u0669\u066b]+[%\u066a]/), p.locator('input[type="month"], input[type="date"]')] },
];

for (const vp of VIEWPORTS) {
  test(`login page ${vp.name} (Arabic)`, async ({ page }) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
    await page.goto('/');
    await expect(page.getByRole('button', { name: 'دخول' })).toBeVisible({ timeout: 15_000 });
    await expect(page).toHaveScreenshot(`login-${vp.name}-ar.png`, { ...SHOT, mask: [page.locator('[role="status"]')] });
  });

  for (const p of PAGES) {
    test(`${p.id} ${vp.name} (Arabic)`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await loginAr(page);
      // on mobile the sidebar is an off-canvas drawer
      if (vp.name === 'mobile') {
        await page.getByRole('button', { name: 'فتح القائمة' }).click();
      }
      await page.getByRole('navigation').getByText(p.nav!, { exact: true }).click();
      if (vp.name === 'mobile') {
        // the off-canvas drawer must be closed before the screenshot: on a slow runner it is still
        // sliding away, and the diff then shows the drawer instead of the page
        await expect(page.getByRole('button', { name: 'فتح القائمة' })).toHaveAttribute('aria-expanded', 'false');
      }
      // not networkidle: dashboard polls every ~2s. Wait for the page heading, then let charts settle.
      await expect(page.locator('#main-content h2, #main-content h3').first()).toBeVisible({ timeout: 15_000 });
      await page.waitForTimeout(1500);
      await p.prepare?.(page);
      // park the pointer: after the nav click it sits over whatever is under the menu item (on mobile the
      // sign-out button of hours-payroll), and the hover colour then flips the pixels from run to run
      await page.mouse.move(0, 0);
      await expect(page).toHaveScreenshot(`${p.id}-${vp.name}-ar.png`, {
        ...SHOT,
        mask: [page.locator('[role="status"]'), ...p.mask(page)],
      });
    });
  }
}
