import { test, expect, Page } from '@playwright/test';
import { createRequire } from 'node:module';

// Automated accessibility scan (axe-core, WCAG 2.0 A and AA rules) of the main pages, Arabic and English,
// light and dark. Critical violations fail the run. Serious ones (mostly colour contrast) are written to the
// test report as an attachment and to the log, so they can be fixed page by page without blocking releases.
const require = createRequire(import.meta.url);
const AXE_PATH = require.resolve('axe-core/axe.min.js');

const PAGES = [
  'dashboard', 'pos', 'medicines', 'inventory', 'shifts', 'finance', 'employees', 'settings',
  // customer, insurance, stock-control and money pages: same scan, so a contrast or label regression on
  // these is caught in CI instead of in a screenshot review
  'customers', 'insurance', 'recalls', 'controlled', 'delivery', 'ledger', 'payroll', 'transfers', 'stockledger',
];

async function loginAs(page: Page, lang: 'ar' | 'en', theme: 'light' | 'dark') {
  await page.addInitScript(([l, th]) => {
    localStorage.setItem('pharmacore_lang', l);
    localStorage.setItem('pharmacore_theme', th);
  }, [lang, theme]);
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('button[type="submit"]').first().click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

async function scan(page: Page) {
  await page.addScriptTag({ path: AXE_PATH });
  return page.evaluate(async () => {
    const result = await (window as any).axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] } });
    return result.violations.map((v: any) => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, sample: v.nodes[0]?.target?.join(' ') }));
  });
}

for (const lang of ['ar', 'en'] as const) {
  for (const theme of ['light', 'dark'] as const) {
    test(`axe: main pages, ${lang}, ${theme}`, async ({ page }, testInfo) => {
      test.setTimeout(360_000);
      await loginAs(page, lang, theme);
      const report: Record<string, unknown> = {};
      const critical: string[] = [];
      for (const id of PAGES) {
        await page.evaluate((h) => { window.location.hash = `#/${h}`; }, id);
        await page.waitForLoadState('networkidle').catch(() => {});
        await page.waitForTimeout(600);
        const violations = await scan(page);
        report[id] = violations;
        for (const v of violations) if (v.impact === 'critical') critical.push(`${id}: ${v.id} (${v.nodes}) ${v.sample}`);
      }
      await testInfo.attach(`axe-${lang}-${theme}.json`, { body: JSON.stringify(report, null, 2), contentType: 'application/json' });
      console.log(`AXE ${lang}/${theme}: ${JSON.stringify(report)}`);
      expect(critical, 'critical accessibility violations').toEqual([]);
    });
  }
}
