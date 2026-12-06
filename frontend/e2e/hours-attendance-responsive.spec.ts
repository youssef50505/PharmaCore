import { test, expect } from '@playwright/test';

// #1552: the daily attendance report is 12 columns wide and 136px wider than its card at 1024x768. The
// employee column is now pinned to the card's inline start, so scrolling across to the trailing columns
// never loses track of whose row is on screen.

async function openHours(page: any) {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'ar'));
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 45_000 });
  await page.goto('/#/hours', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(3000);
}

function readReport(page: any) {
  return page.evaluate(() => {
    const tables = Array.from(document.querySelectorAll('table')) as HTMLElement[];
    const t = tables[tables.length - 1];
    const card = t.closest('div.overflow-x-auto') as HTMLElement;
    const ths = Array.from(t.querySelectorAll('thead th')) as HTMLElement[];
    const firstCell = t.querySelector('tbody tr:first-child td') as HTMLElement;
    const cr = card.getBoundingClientRect();
    const inside = (el: HTMLElement) => {
      const r = el.getBoundingClientRect();
      return r.left >= cr.left - 1 && r.right <= cr.right + 1;
    };
    return {
      cols: ths.length,
      cardClient: card.clientWidth,
      tableScroll: t.scrollWidth,
      scrollLeft: Math.round(card.scrollLeft),
      employeeHeader: (ths[0].textContent || '').trim(),
      employeeHeaderInside: inside(ths[0]),
      employeeCellInside: firstCell ? inside(firstCell) : null,
      employeeCellText: firstCell ? (firstCell.textContent || '').trim().slice(0, 20) : null,
      lastHeader: (ths[ths.length - 1].textContent || '').trim(),
      lastHeaderInside: inside(ths[ths.length - 1]),
      docScroll: document.documentElement.scrollWidth,
      win: window.innerWidth,
    };
  });
}

test('the employee column stays readable while the report scrolls at 1024x768', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openHours(page);

  const atRest = await readReport(page);
  expect(atRest.cols).toBe(12);
  expect(atRest.employeeHeader).toBe('الموظف');
  expect(atRest.tableScroll).toBeGreaterThan(atRest.cardClient); // the card scrolls, that is expected for 12 columns
  expect(atRest.employeeHeaderInside).toBe(true);

  // scroll across to the trailing columns: the deduction and net columns come into view
  const scrolled = await page.evaluate(() => {
    const tables = Array.from(document.querySelectorAll('table')) as HTMLElement[];
    const card = tables[tables.length - 1].closest('div.overflow-x-auto') as HTMLElement;
    card.scrollLeft = -card.scrollWidth; // RTL: far end
    return Math.round(card.scrollLeft);
  });
  await page.waitForTimeout(400);
  const after = await readReport(page);

  expect(Math.abs(scrolled)).toBeGreaterThan(0);
  expect(after.scrollLeft).toBe(scrolled);
  // the row's owner is still on screen at the far end, and the trailing column is now readable
  expect(after.employeeHeaderInside).toBe(true);
  expect(after.employeeCellInside).toBe(true);
  expect(after.lastHeaderInside).toBe(true);
  expect(after.docScroll).toBeLessThanOrEqual(after.win);
});

test('the report fits its card at 1366x768', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openHours(page);
  const m = await readReport(page);

  expect(m.cols).toBe(12);
  expect(m.tableScroll).toBeLessThanOrEqual(m.cardClient + 1);
  expect(m.employeeHeaderInside).toBe(true);
  expect(m.lastHeaderInside).toBe(true);
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
});
