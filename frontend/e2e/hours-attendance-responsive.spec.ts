import { test, expect } from '@playwright/test';

// #1552: the daily attendance report is 12 columns wide and used to be 136px wider than its card at 1024x768,
// pushing the page sideways. #1566 tightened the cell padding and let the card scroll, so at 1024x768 the whole
// report now sits inside its card with every column readable, including the two advance columns at the trailing
// end (خصم سلف and الصافي بعد السلف), which used to be the first thing to fall off the edge.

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
    const card = (t.closest('div.overflow-x-auto') as HTMLElement) || t.parentElement!;
    const cr = card.getBoundingClientRect();
    const ths = Array.from(t.querySelectorAll('thead th')) as HTMLElement[];
    const cells = Array.from(t.querySelectorAll('tbody tr:first-child td')) as HTMLElement[];
    const inside = (el: HTMLElement) => {
      const r = el.getBoundingClientRect();
      return r.left >= cr.left - 1 && r.right <= cr.right + 1;
    };
    const boxes = ths.map((th) => {
      const r = th.getBoundingClientRect();
      return {
        text: (th.textContent || '').trim(),
        left: Math.round(r.left),
        right: Math.round(r.right),
        width: Math.round(r.width),
        inside: inside(th),
        // a wrapped header must still fit its own cell: no horizontal spill and no vertical cut
        spills: th.scrollWidth > th.clientWidth + 1 || th.scrollHeight > th.clientHeight + 1,
        cellSpills: cells[ths.indexOf(th)] ? cells[ths.indexOf(th)].scrollWidth > cells[ths.indexOf(th)].clientWidth + 1 : null,
      };
    });
    return {
      cols: ths.length,
      cardClient: card.clientWidth,
      tableScroll: t.scrollWidth,
      boxes,
      docScroll: document.documentElement.scrollWidth,
      win: window.innerWidth,
    };
  });
}

function check(m: any) {
  expect(m.cols).toBe(12);
  expect(m.boxes[0].text).toBe('الموظف');
  // the report fits its card: no sideways spill of the page, no column cut off inside the card
  expect(m.tableScroll).toBeLessThanOrEqual(m.cardClient + 1);
  expect(m.docScroll).toBeLessThanOrEqual(m.win);
  for (const b of m.boxes) {
    expect(b.inside, `${b.text} sits outside the card`).toBe(true);
    expect(b.spills, `${b.text} is cut off inside its cell`).toBe(false);
    expect(b.width).toBeGreaterThan(20);
  }
  // the two advance columns are the trailing end of the report and both must be readable on the same screen
  const advance = m.boxes.find((b: any) => b.text === 'خصم سلف');
  const net = m.boxes.find((b: any) => b.text === 'الصافي بعد السلف');
  expect(advance, 'the advance deduction column is missing').toBeTruthy();
  expect(net, 'the net-after-advances column is missing').toBeTruthy();
  expect(advance.width).toBeGreaterThanOrEqual(40);
  expect(net.width).toBeGreaterThanOrEqual(60);
  // RTL: the pay column reads first, then the advance deduction, then the net after advances, each one further left,
  // and the three never overlap
  const pay = m.boxes.find((b: any) => b.text === 'المرتب');
  expect(pay.right).toBeGreaterThan(advance.right);
  expect(advance.right).toBeGreaterThan(net.right);
  expect(net.right).toBeLessThanOrEqual(advance.left + 1);
  expect(advance.right).toBeLessThanOrEqual(pay.left + 1);
}

test('the attendance report fits its card at 1024x768, advance columns included', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await openHours(page);
  check(await readReport(page));
});

test('the attendance report fits its card at 1366x768', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openHours(page);
  check(await readReport(page));
});
