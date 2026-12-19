import { Page, expect, test } from '@playwright/test';
import { login } from './helpers';

/**
 * A printed label is the paper the customer takes home, so a name that is cut is a label that promises a dose and
 * does not state it. The sheet prints through an iframe, which means its layout exists only in a browser: jsdom has
 * no layout engine and reports 0 for every height, so a unit test can guard the CSS but cannot measure the box.
 * This spec measures it where it is real - the same scrollHeight against the same box the printer gets - on every
 * preset, with the longest name in the catalogue. It fails if the name is cut, if the cell overflows the paper edge
 * (the defect that clipped the first line at 0.25mm), or if an ellipsis reaches the document.
 */

type Measured = {
  preset: string;
  printed: boolean;
  names: { text: string; scroll: number; box: number }[];
  cellsOverflow: number;
  ellipsis: boolean;
};

async function longestNamedMedicine(page: Page): Promise<{ name: string; barcode: string }> {
  // read it the way the page reads it: the app's own client, with the session it already has
  const answer = await page.evaluate(async () => {
    const token = localStorage.getItem('pharmacore_token');
    const res = await fetch('/api/medicines?limit=100', { headers: token ? { Authorization: `Bearer ${token}` } : {} });
    if (!res.ok) return { failed: `${res.status} ${(await res.text()).slice(0, 160)}` };
    return { rows: (await res.json()) as { name?: string; name_ar?: string; name_en?: string; barcode?: string }[] };
  });
  expect(answer.failed, 'the medicine list answers').toBeUndefined();
  const rows = answer.rows || [];
  // the list endpoint names a medicine differently from the detail endpoint; take whichever it sent
  const usable = rows
    .map((r) => ({ name: r.name || r.name_ar || r.name_en || '', barcode: r.barcode || '' }))
    .filter((r) => r.name && r.barcode);
  expect(usable.length, 'the demo data carries a medicine with a barcode').toBeGreaterThan(0);
  // deterministic: longest first, and the barcode breaks a tie so two runs cannot pick different medicines
  return usable.sort((a, b) => b.name.length - a.name.length || a.barcode.localeCompare(b.barcode))[0];
}

async function measure(page: Page, preset: string): Promise<Measured> {
  await page.selectOption('select[aria-label="Label sheet"], select[aria-label="نوع ورق الملصقات"]', preset);
  await page.getByRole('button', { name: /Print Labels|طباعة الملصقات/ }).first().click();
  // wait for the document itself, not for a guessed delay: the sheet is built synchronously, so a fixed wait is
  // either wasted or too short on a loaded CI box, and either way it makes the spec flaky
  await expect
    .poll(() => page.evaluate(() => !!document.querySelector('iframe[aria-hidden="true"]')), { timeout: 10_000, intervals: [100, 250, 500] })
    .toBe(true);
  return page.evaluate((p) => {
    const frame = document.querySelector('iframe[aria-hidden="true"]');
    const doc = frame && frame.contentDocument;
    if (!doc) return { preset: p, printed: false, names: [], cellsOverflow: 0, ellipsis: false };
    // the element hugs its own content, so its clientHeight cannot answer "was it cut": the box it may occupy is
    // the max-height the sheet declares, and a scrollHeight past that box is a line the printer will not show
    const names = Array.from(doc.querySelectorAll('.name')).map((el) => ({
      text: el.textContent || '',
      scroll: (el as HTMLElement).scrollHeight,
      box: parseFloat(getComputedStyle(el as Element).maxHeight) || 0,
    }));
    const cellsOverflow = Array.from(doc.querySelectorAll('.cell')).filter((el) => {
      const cell = el as HTMLElement;
      return cell.scrollHeight > cell.clientHeight + 1 || cell.scrollWidth > cell.clientWidth + 1;
    }).length;
    return { preset: p, printed: true, names, cellsOverflow, ellipsis: doc.documentElement.outerHTML.includes('…') };
  }, preset);
}

test.describe('label sheet: the name prints whole or the sheet is refused', () => {
  test('the longest name in the catalogue, on every preset', async ({ page }) => {
    await login(page, 'admin', 'admin123');
    await page.getByRole('navigation').getByText('Barcode & QR Studio', { exact: true }).click();

    const med = await longestNamedMedicine(page);
    const scan = page.locator('input[aria-label="Medicine barcode"], input[aria-label="باركود الدواء"]');
    await scan.fill(med.barcode);
    await scan.press('Enter');
    // the card is up once the print control is there: the studio shows whichever name the UI language selects
    await expect(page.getByRole('button', { name: /Print Labels|طباعة الملصقات/ }).first()).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(med.barcode, { exact: false }).first()).toBeVisible({ timeout: 15_000 });

    // a full page of labels: the last cells sit against the paper edge, which is where a clipped barcode lives
    await page.locator('input[aria-label="Label copies"], input[aria-label="عدد الملصقات"]').fill('24');

    for (const preset of ['a4', 'roll']) {
      const m = await measure(page, preset);
      // the sheet has to print: refusing every name would also never cut one, and would leave the shop unable to
      // label a box. The refusal path is for a name that truly does not fit, not for a preset that fits nothing.
      expect(m.printed, `${preset}: the longest name in the catalogue still prints`).toBe(true);
      expect(m.ellipsis, `${preset}: no ellipsis in the printed document`).toBe(false);
      expect(m.cellsOverflow, `${preset}: every cell fits its own content, nothing clipped at the paper edge`).toBe(0);
      expect(m.names.length, `${preset}: the sheet carries the labels`).toBeGreaterThan(0);
      for (const name of m.names) {
        expect(name.box, `${preset}: the name box is declared`).toBeGreaterThan(0);
        expect(name.scroll, `${preset}: the name is cut ("${name.text.slice(0, 24)}")`).toBeLessThanOrEqual(name.box + 1);
      }
      await page.evaluate(() => document.querySelectorAll('iframe[aria-hidden="true"]').forEach((f) => f.remove()));
    }
  });
});
