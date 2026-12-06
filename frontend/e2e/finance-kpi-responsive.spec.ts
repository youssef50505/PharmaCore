import { test, expect } from '@playwright/test';

// #1553: the daily-close KPI row kept five cards across at 1024x768, so the currency amounts wrapped onto
// two and three lines inside the cards. The row now reflows below the 5-across breakpoint.

async function openFinance(page: any) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 45_000 });
  await page.goto('/#/finance', { waitUntil: 'domcontentloaded' });
  await page.locator('table').first().waitFor({ timeout: 30_000 });
  await page.waitForTimeout(1500);
}

function readKpiRow(page: any) {
  return page.evaluate(() => {
    const grid = (Array.from(document.querySelectorAll('div')) as HTMLElement[]).find(
      (d) => String(d.className).includes('grid-cols') && d.querySelectorAll(':scope > div').length >= 5
    ) as HTMLElement;
    const cards = Array.from(grid.querySelectorAll(':scope > div')) as HTMLElement[];
    return {
      cards: cards.map((c) => ({
        w: Math.round(c.getBoundingClientRect().width),
        h: Math.round(c.getBoundingClientRect().height),
        clipped: c.scrollWidth > c.clientWidth + 1,
      })),
      rows: new Set(cards.map((c) => Math.round(c.getBoundingClientRect().top))).size,
      docScroll: document.documentElement.scrollWidth,
      win: window.innerWidth,
    };
  });
}

test('the KPI row reflows at 1024x768 and the amounts stay on one line', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openFinance(page);
  const m = await readKpiRow(page);

  expect(m.cards.length).toBe(5);
  // the five cards no longer share one 718px row: they wrap onto a second row
  expect(m.rows).toBeGreaterThanOrEqual(2);
  for (const c of m.cards) {
    // each card is wide enough for its amount, and nothing is clipped inside it
    expect(c.w).toBeGreaterThanOrEqual(200);
    expect(c.clipped).toBe(false);
    // one amount line plus its label: a wrapped amount would push the card past this
    expect(c.h).toBeLessThanOrEqual(80);
  }
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
});

test('the KPI row keeps all five cards on one row at 1366x768', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openFinance(page);
  const m = await readKpiRow(page);

  expect(m.cards.length).toBe(5);
  expect(m.rows).toBe(1);
  for (const c of m.cards) {
    expect(c.w).toBeGreaterThanOrEqual(185);
    expect(c.clipped).toBe(false);
  }
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
});
