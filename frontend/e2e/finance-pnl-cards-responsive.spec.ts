import { test, expect } from '@playwright/test';

// #1553, the half #1600 did not cover: the P&L cards on the finance page switched to four columns at the `lg`
// breakpoint, which is exactly 1024px. Four cards across a card-sized column left each one 168px wide, and the
// currency amounts wrapped onto three lines (the first grid's cards measured 151px tall against 103px at 1366).
// Below 1280px the grid now stays at two columns: 352px per card, the amount back on one line.
//
// The assertions are the measurement, not the class name: how many rows the cards land on, how wide each card
// is, and how tall it is. On the old grid at 1024 this test fails on all three.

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

// the two four-card grids on the page: the P&L cards and the ratio cards under them
function readCardGrids(page: any) {
  return page.evaluate(() => {
    const grids = (Array.from(document.querySelectorAll('div')) as HTMLElement[]).filter(
      (d) => String(d.className).includes('grid-cols') && d.querySelectorAll(':scope > div').length === 4
    );
    return {
      grids: grids.map((g) => {
        const cards = Array.from(g.querySelectorAll(':scope > div')) as HTMLElement[];
        return {
          rows: new Set(cards.map((c) => Math.round(c.getBoundingClientRect().top))).size,
          cards: cards.map((c) => ({
            w: Math.round(c.getBoundingClientRect().width),
            h: Math.round(c.getBoundingClientRect().height),
            clipped: c.scrollWidth > c.clientWidth + 1,
          })),
        };
      }),
      docScroll: document.documentElement.scrollWidth,
      win: window.innerWidth,
    };
  });
}

test('the P&L cards reflow to two columns at 1024x768 and every amount fits on one line', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openFinance(page);
  const m = await readCardGrids(page);

  expect(m.grids.length).toBe(2);
  for (const g of m.grids) {
    expect(g.cards.length).toBe(4);
    // two columns, not four: four cards on a 718px page cannot be wide enough for a money figure
    expect(g.rows).toBe(2);
    for (const c of g.cards) {
      expect(c.w).toBeGreaterThanOrEqual(300);
      expect(c.clipped).toBe(false);
      // one amount line; the three-line amount on the old grid measured 122 to 151 here
      expect(c.h).toBeLessThanOrEqual(110);
    }
  }
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
});

test('the P&L cards keep four columns at 1366x768', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openFinance(page);
  const m = await readCardGrids(page);

  expect(m.grids.length).toBe(2);
  for (const g of m.grids) {
    expect(g.cards.length).toBe(4);
    expect(g.rows).toBe(1);
    for (const c of g.cards) {
      expect(c.w).toBeGreaterThanOrEqual(200);
      expect(c.clipped).toBe(false);
      expect(c.h).toBeLessThanOrEqual(110);
    }
  }
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
});
