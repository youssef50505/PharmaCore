import { test, expect } from '@playwright/test';

// #1555: at 1024x768 the expiring-batches table is 40px wider than its card, so the actions column (and
// its two buttons) sat outside the visible area at rest. The column is now pinned to the card's inline end,
// so it stays readable and hittable while the other columns scroll under it.

async function openExpirations(page: any) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 45_000 });
  await page.goto('/#/expirations', { waitUntil: 'domcontentloaded' });
  await page.locator('table').first().waitFor({ timeout: 30_000 });
  await page.waitForTimeout(1200);
}

test('the actions column stays inside the card at rest at 1024x768', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openExpirations(page);

  const m = await page.evaluate(() => {
    const t = document.querySelector('table') as HTMLElement;
    const card = t.closest('div.overflow-x-auto') as HTMLElement;
    const ths = Array.from(t.querySelectorAll('th')) as HTMLElement[];
    const header = ths[ths.length - 1];
    const cell = t.querySelector('tbody tr:first-child td:last-child') as HTMLElement;
    const btns = Array.from(cell.querySelectorAll('button')) as HTMLElement[];
    const cr = card.getBoundingClientRect();
    const inside = (el: HTMLElement) => {
      const r = el.getBoundingClientRect();
      return r.left >= cr.left - 1 && r.right <= cr.right + 1;
    };
    return {
      scrollLeft: Math.round(card.scrollLeft),
      cardClient: card.clientWidth,
      tableScroll: t.scrollWidth,
      headerText: (header.textContent || '').trim(),
      headerInside: inside(header),
      headerWidth: Math.round(header.getBoundingClientRect().width),
      buttons: btns.map((b) => ({
        text: (b.textContent || '').trim(),
        inside: inside(b),
        clipped: b.scrollWidth > b.clientWidth + 1,
      })),
      cellsOverflow: Array.from(t.querySelectorAll('th,td')).filter((c) => {
        const el = c as HTMLElement;
        return el.scrollWidth > el.clientWidth + 1;
      }).length,
      docScroll: document.documentElement.scrollWidth,
      win: window.innerWidth,
    };
  });

  // measured without scrolling the card first: the actions must already be visible
  expect(m.scrollLeft).toBe(0);
  // #2125/#2126: the table now fits its card, so the card does not scroll sideways at all at 1024 - and it fits
  // without squeezing a cell, which is what drew the expiry date over its own day count. The condition stays, what
  // it checks is the current fact: no horizontal scroll, and no cell whose content is wider than its box.
  expect(m.tableScroll).toBeLessThanOrEqual(m.cardClient + 1);
  expect(m.cellsOverflow).toBe(0);
  expect(m.headerText).toBe('إجراءات');
  expect(m.headerInside).toBe(true);
  expect(m.headerWidth).toBeGreaterThanOrEqual(120);
  expect(m.buttons.map((b) => b.text)).toEqual(['مرتجع للمورد', 'إعدام']);
  for (const b of m.buttons) {
    expect(b.inside).toBe(true);
    expect(b.clipped).toBe(false);
  }
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
});

test('the actions column keeps its room at 1366x768', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openExpirations(page);

  const m = await page.evaluate(() => {
    const t = document.querySelector('table') as HTMLElement;
    const card = t.closest('div.overflow-x-auto') as HTMLElement;
    const ths = Array.from(t.querySelectorAll('th')) as HTMLElement[];
    const header = ths[ths.length - 1];
    const cell = t.querySelector('tbody tr:first-child td:last-child') as HTMLElement;
    const btns = Array.from(cell.querySelectorAll('button')) as HTMLElement[];
    return {
      cardClient: card.clientWidth,
      tableScroll: t.scrollWidth,
      headerWidth: Math.round(header.getBoundingClientRect().width),
      cellWidth: Math.round(cell.getBoundingClientRect().width),
      buttons: btns.map((b) => ({ w: Math.round(b.getBoundingClientRect().width), clipped: b.scrollWidth > b.clientWidth + 1 })),
    };
  });

  // the table fits the card at this width, and the two labels still have room inside their cell
  expect(m.tableScroll).toBeLessThanOrEqual(m.cardClient + 1);
  expect(m.headerWidth).toBeGreaterThanOrEqual(190);
  expect(m.cellWidth).toBeGreaterThanOrEqual(190);
  for (const b of m.buttons) {
    expect(b.clipped).toBe(false);
    expect(b.w).toBeGreaterThanOrEqual(55);
  }
});
