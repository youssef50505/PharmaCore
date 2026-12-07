import { test, expect, Page } from '@playwright/test';

// The two catalogue tables at 1024x768 (Arabic RTL), measured against their card.
//
// Measured on c08e0659 before the fix, at 1024 only (they fit at 1280 and 1366):
//   medicines: table 778 in a 718 card, 60px past the card, the إجراءات column cut off, two cells overflowing.
//   controlled register: table 753 in a 718 card, 35px, الطبيب cut off.
// A horizontal scroller inside the card is not the answer here: a pharmacist must see إجراءات and الطبيب
// without guessing they exist, so the tables now fit at 1024 without dropping a column or shrinking the font.
//
// The assertions are the measurement: the table's width against the card's, every header inside the card,
// and no cell whose content is wider than the cell. The numbers for all three viewports are in the PR.

const VIEWPORTS = [1024, 1280, 1366];
// both languages: the English headers and names are longer than the Arabic ones, and a fix that only fits
// Arabic is half a fix - the product runs in both.
const LANGS: ('ar' | 'en')[] = ['ar', 'en'];

async function login(page: Page, lang: 'ar' | 'en') {
  await page.addInitScript((l) => localStorage.setItem('pharmacore_lang', l), lang);
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 45_000 });
}

// The register lists movements of controlled drugs, and the demo seed has none: give it one through the
// API the page itself uses, so the table exists to be measured. The barcode is fixed, so a second run of
// this spec finds the medicine already there and the create is refused as a duplicate - which is fine.
async function seedControlledMovement(page: Page) {
  const loginResp = await page.request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  const token = (await loginResp.json()).access_token;
  const headers = { Authorization: `Bearer ${token}` };
  const meds = await (await page.request.get('/api/medicines?limit=1', { headers })).json();
  const list = Array.isArray(meds) ? meds : meds.items || [];
  const branchId = list[0]?.branch_id ?? 1;
  await page.request.post('/api/medicines', {
    headers,
    data: {
      barcode: 'RESP-CONT-1', name_en: 'Responsive Probe Narcotic', name_ar: 'مخدر لقياس العرض',
      purchase_price: 10, selling_price: 15, controlled_class: 'narcotic',
      initial_quantity: 20, batch_number: 'RESP-1', branch_id: branchId, expiry_date: '2028-01-31',
    },
  });
  // the widths that made the register 753 in a 718 card come from the prescription columns: a patient with
  // a 14-digit national id and a prescriber with a licence. A receipt-only register leaves them empty and
  // measures narrow, so the sale below is what the measurement is against.
  const found = await (await page.request.get('/api/medicines/barcode/RESP-CONT-1', { headers })).json();
  if (!found?.id) return;
  // a sale needs an open drawer; the demo database has one, a fresh one does not
  await page.request.post('/api/shifts/open', { headers, data: { branch_id: branchId, opening_cash: 0 } });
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
    const rtl = getComputedStyle(t).direction === 'rtl';
    return {
      win: window.innerWidth,
      docScroll: document.documentElement.scrollWidth,
      cardClient: card.clientWidth,
      cardScroll: card.scrollWidth,
      tableW: Math.round(t.getBoundingClientRect().width),
      headers: headers.map((h) => ({
        text: (h.textContent || '').trim(),
        w: Math.round(h.getBoundingClientRect().width),
        // RTL: the column is cut off when its left edge falls past the card's left edge
        outside: rtl
          ? Math.round(h.getBoundingClientRect().left) < Math.round(cardBox.left) - 1
          : Math.round(h.getBoundingClientRect().right) > Math.round(cardBox.right) + 1,
      })),
      overflowing: bodyCells.filter((c) => c.scrollWidth > c.clientWidth + 1).map((c) => (c.textContent || '').trim().slice(0, 30)),
      fontPx: parseFloat(getComputedStyle(headers[0]).fontSize),
    };
  });
}

function expectFits(m: any, columnThatMatters: string) {
  // the table is the card's width, so nothing is behind a scroll a pharmacist has to discover
  expect(m.tableW).toBeLessThanOrEqual(m.cardClient + 1);
  expect(m.cardScroll).toBeLessThanOrEqual(m.cardClient + 1);
  // and the page itself does not scroll sideways
  expect(m.docScroll).toBeLessThanOrEqual(m.win + 1);
  // every header sits inside the card: no column cut off
  const outside = m.headers.filter((h: any) => h.outside).map((h: any) => h.text);
  expect(outside).toEqual([]);
  // the column main named is present and has room
  const col = m.headers.find((h: any) => h.text.includes(columnThatMatters));
  expect(col, `no ${columnThatMatters} column`).toBeTruthy();
  expect(col.w).toBeGreaterThan(0);
  // nothing clipped inside a cell
  expect(m.overflowing).toEqual([]);
  // no font shrinking to make it fit
  expect(m.fontPx).toBeGreaterThanOrEqual(12);
}

for (const lang of LANGS) {
  for (const width of VIEWPORTS) {
    test(`medicines table fits its card at ${width} ${lang} and the actions column is not cut off`, async ({ page }) => {
      await page.setViewportSize({ width, height: 768 });
      await login(page, lang);
      await page.goto('/#/medicines', { waitUntil: 'domcontentloaded' });
      await page.locator('table').first().waitFor({ timeout: 30_000 });
      await page.waitForTimeout(800);
      const m = await measure(page);
      console.log(`MEASURED medicines ${lang} ${width}: table ${m.tableW} in card ${m.cardClient}`);
      expectFits(m, lang === 'ar' ? 'إجراءات' : 'Actions');
    });

    test(`controlled register fits its card at ${width} ${lang} and the prescriber column is not cut off`, async ({ page }) => {
      await page.setViewportSize({ width, height: 768 });
      await seedControlledMovement(page);
      await login(page, lang);
      await page.goto('/#/controlled', { waitUntil: 'domcontentloaded' });
      await page.locator('table').first().waitFor({ timeout: 30_000 });
      await page.waitForTimeout(800);
      const m = await measure(page);
      console.log(`MEASURED controlled ${lang} ${width}: table ${m.tableW} in card ${m.cardClient}`);
      expectFits(m, lang === 'ar' ? 'الطبيب' : 'Prescriber');
    });
  }
}
