import { test, expect, Page } from '@playwright/test';

// The two catalogue tables at 1024x768 and up, in Arabic and in English, measured against their card.
//
// Measured on c08e0659 at 1024 in Arabic: the medicines table 800 wide in a 718 card and the controlled
// register 774 in 718, with the إجراءات and الطبيب columns past the card. The register fits now in both
// languages (718 in 718). The medicines table fits in Arabic, but in English it needs 754 in a 718 card:
// the English headers and names are longer. Rather than break a drug name mid-word or shorten a header
// that describes two prices, the card scrolls sideways and the actions column is pinned to its end, so
// the buttons are in view without scrolling and the page itself never scrolls.
//
// The assertions are the measurement, taken after document.fonts.ready (the Arabic webfont changes every
// column's width): the page does not scroll sideways, the card is the scroll container when the table is
// wider, the actions column sits inside the card before and after scrolling, no cell's content is wider
// than the cell, and the cell font is not shrunk. The expiry column carries a 72px floor: its date cannot
// break, and without the floor the table squeezed it and clipped the last Arabic digit.

const VIEWPORTS = [1024, 1280, 1366];
const LANGS: ('ar' | 'en')[] = ['ar', 'en'];
const ACTIONS = { ar: 'إجراءات', en: 'Actions' } as const;
const PRESCRIBER = { ar: 'الطبيب', en: 'Prescriber' } as const;

async function login(page: Page, lang: 'ar' | 'en') {
  await page.addInitScript((l) => localStorage.setItem('pharmacore_lang', l), lang);
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 45_000 });
}

// The register lists movements of controlled drugs and the demo seed has none: give it one through the
// API the page itself uses, so the table exists to be measured. The barcode is fixed, so a second run
// finds the medicine already there - the create is refused as a duplicate, which is fine.
async function seedControlledMovement(page: Page) {
  const loginResp = await page.request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  const admin = await loginResp.json();
  const headers = { Authorization: `Bearer ${admin.access_token}` };
  // the signed-in user's own branch. `/api/medicines` without a branch answers from the default branch, and a probe
  // medicine created there never reaches the register this spec measures (#2333).
  const branchId = admin.user.branch_id;
  await page.request.post('/api/medicines', {
    headers,
    data: {
      barcode: 'RESP-CONT-1', name_en: 'Responsive Probe Narcotic', name_ar: 'مخدر لقياس العرض',
      purchase_price: 10, selling_price: 15, controlled_class: 'narcotic',
      initial_quantity: 20, batch_number: 'RESP-1', branch_id: branchId, expiry_date: '2028-01-31',
    },
  });
  const found = await (await page.request.get('/api/medicines/barcode/RESP-CONT-1', { headers })).json();
  if (!found?.id) return;
  // a sale needs an open drawer; the demo database has one, a fresh one does not
  await page.request.post('/api/shifts/open', { headers, data: { branch_id: branchId, opening_cash: 0 } });
  // the widths that made the register 774 in a 718 card come from the prescription columns: a patient with
  // a 14-digit national id and a prescriber with a licence
  await page.request.post('/api/sales', {
    headers,
    data: {
      branch_id: branchId, payment_method: 'cash', amount_paid: 100,
      items: [{ medicine_id: found.id, quantity: 1 }],
      controlled_dispensing: {
        [found.id]: {
          prescription_no: 'RX-2026-1187',
          patient_name: 'محمد عبد الرحمن السيد',
          patient_national_id: '29807151234567',
          prescriber_name: 'د. أحمد مصطفى عبد العال',
          prescriber_license: '145632',
        },
      },
    },
  });
}

function measure(page: Page) {
  return page.evaluate(async () => {
    // the Arabic webfont changes every column's width: measure after it is in, not before
    await document.fonts.ready;
    await new Promise((r) => requestAnimationFrame(() => r(null)));
    const t = document.querySelector('table') as HTMLElement;
    const card = t.parentElement as HTMLElement;
    const cardBox = card.getBoundingClientRect();
    const headers = Array.from(t.querySelectorAll('thead th')) as HTMLElement[];
    const bodyCells = Array.from(t.querySelectorAll('tbody td')) as HTMLElement[];
    return {
      win: window.innerWidth,
      docScroll: document.documentElement.scrollWidth,
      cardClient: card.clientWidth,
      cardScroll: card.scrollWidth,
      cardBox: { left: Math.round(cardBox.left), right: Math.round(cardBox.right) },
      tableW: t.scrollWidth,
      headers: headers.map((h) => {
        const b = h.getBoundingClientRect();
        return { text: (h.textContent || '').trim(), w: Math.round(b.width), left: Math.round(b.left), right: Math.round(b.right) };
      }),
      overflowing: bodyCells.filter((c) => c.scrollWidth > c.clientWidth + 1).map((c) => (c.textContent || '').trim().slice(0, 30)),
      // the expiry date is the one value a pharmacist acts on: a clipped date reads as a different date,
      // so it is checked on its own, not only as part of the cell sweep above
      clippedDates: (Array.from(t.querySelectorAll('tbody td')) as HTMLElement[])
        .flatMap((c) => Array.from(c.querySelectorAll('div, span')) as HTMLElement[])
        .filter((d) => /\d{2}\/\d{2}\/\d{4}|\d{4}-\d{2}-\d{2}/.test(d.textContent || ''))
        .filter((d) => d.scrollWidth > d.clientWidth + 1)
        .map((d) => (d.textContent || '').trim().slice(0, 20)),
      fontPx: parseFloat(getComputedStyle(headers[0]).fontSize),
    };
  });
}

function scrollCardToEnd(page: Page) {
  return page.evaluate(() => {
    const t = document.querySelector('table') as HTMLElement;
    const card = t.parentElement as HTMLElement;
    const rtl = getComputedStyle(card).direction === 'rtl';
    card.scrollLeft = rtl ? -card.scrollWidth : card.scrollWidth;
  });
}

function insideCard(col: any, m: any) {
  return col.left >= m.cardBox.left - 1 && col.right <= m.cardBox.right + 1;
}

for (const lang of LANGS) {
  for (const width of VIEWPORTS) {
    test(`medicines: page never scrolls sideways and the actions stay in view at ${width} ${lang}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 768 });
      await login(page, lang);
      await page.goto('/#/medicines', { waitUntil: 'networkidle' });
      await page.locator('table').first().waitFor({ timeout: 30_000 });
      await page.waitForTimeout(600);

      const m = await measure(page);
      console.log(`MEASURED medicines ${lang} ${width}: table ${m.tableW} in card ${m.cardClient}, page ${m.docScroll}/${m.win}`);

      // 1. the page itself never scrolls sideways
      expect(m.docScroll).toBeLessThanOrEqual(m.win + 1);
      // 2. when the table is wider than the card, the card is the scroll container
      if (m.tableW > m.cardClient + 1) {
        expect(m.cardScroll).toBeGreaterThan(m.cardClient + 1);
      }
      // 3. the actions column is inside the card before any scroll...
      const actions = m.headers.find((h: any) => h.text.includes(ACTIONS[lang]));
      expect(actions, `no ${ACTIONS[lang]} column`).toBeTruthy();
      expect(insideCard(actions, m)).toBe(true);
      // ...and still inside it after the card is scrolled to its end
      await scrollCardToEnd(page);
      await page.waitForTimeout(250);
      const after = await measure(page);
      const actionsAfter = after.headers.find((h: any) => h.text.includes(ACTIONS[lang]));
      expect(insideCard(actionsAfter, after)).toBe(true);

      // nothing clipped inside a cell, no date cut short, and no font shrinking to make it fit
      expect(after.overflowing).toEqual([]);
      expect(after.clippedDates).toEqual([]);
      expect(after.fontPx).toBeGreaterThanOrEqual(12);
    });

    test(`controlled register fits its card at ${width} ${lang}`, async ({ page }) => {
      await page.setViewportSize({ width, height: 768 });
      await seedControlledMovement(page);
      await login(page, lang);
      await page.goto('/#/controlled', { waitUntil: 'networkidle' });
      await page.locator('table').first().waitFor({ timeout: 30_000 });
      await page.waitForTimeout(600);

      const m = await measure(page);
      console.log(`MEASURED controlled ${lang} ${width}: table ${m.tableW} in card ${m.cardClient}`);

      expect(m.docScroll).toBeLessThanOrEqual(m.win + 1);
      expect(m.tableW).toBeLessThanOrEqual(m.cardClient + 1);
      expect(m.cardScroll).toBeLessThanOrEqual(m.cardClient + 1);
      const prescriber = m.headers.find((h: any) => h.text.includes(PRESCRIBER[lang]));
      expect(prescriber, `no ${PRESCRIBER[lang]} column`).toBeTruthy();
      expect(insideCard(prescriber, m)).toBe(true);
      expect(m.overflowing).toEqual([]);
      expect(m.clippedDates).toEqual([]);
      expect(m.fontPx).toBeGreaterThanOrEqual(12);
    });
  }
}
