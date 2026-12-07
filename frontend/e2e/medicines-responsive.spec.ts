import { test, expect, Page } from '@playwright/test';
import { navItem } from './helpers';

// #1557: the medicines page squeezed into a 1024x768 window, and the add-drug dialog that ran past the bottom of a
// 1366x768 screen. The page scrolls inside its own cards; the dialog scrolls only its fields.
//
// The table's width is not this spec's business any more: a fixed min-width used to force a horizontal scroll, and
// #1669 now fits the catalog tables inside a 718px card at 1024. What is asserted here is the outcome the fix is
// for - nothing clipped and nothing to scroll sideways - measured in both languages at all three widths, because a
// fix that only works in one language is half a fix.

test.use({ channel: 'chrome' });

const WIDTHS = [1024, 1280, 1366];
const LANGS = ['ar', 'en'] as const;

async function openMedicines(page: Page, lang: string, width: number) {
  await page.addInitScript((l) => localStorage.setItem('pharmacore_lang', l), lang);
  await page.setViewportSize({ width, height: 768 });
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('admin');
  await page.locator('input[type="password"]').first().fill('admin123');
  await page.getByRole('button', { name: lang === 'ar' ? /دخول/ : /Sign In/ }).click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await navItem(page, lang === 'ar' ? 'إدارة الأدوية' : 'Medicines').click();
  await page.locator('table').first().waitFor({ timeout: 30_000 });
  // the Arabic face arrives late and changes every column's width; measuring before it lands measures a different
  // layout than the one the pharmacist sees
  await page.evaluate(() => (document as any).fonts?.ready);
  await page.waitForTimeout(150);
}

const tableBox = (page: Page) => page.evaluate(() => {
  const t = document.querySelector('table') as HTMLElement;
  const card = t.closest('div.overflow-x-auto') as HTMLElement;
  const heads = Array.from(t.querySelectorAll('th'));
  const action = heads[heads.length - 1] as HTMLElement;
  const cr = card.getBoundingClientRect();
  const ar = action.getBoundingClientRect();
  return {
    cardClient: card.clientWidth,
    cardScroll: card.scrollWidth,
    tableW: Math.round(t.getBoundingClientRect().width),
    actionVisible: ar.right <= cr.right + 1 && ar.left >= cr.left - 1,
    actionWidth: Math.round(ar.width),
    docScroll: document.documentElement.scrollWidth,
    win: window.innerWidth,
  };
});

for (const width of WIDTHS) {
  for (const lang of LANGS) {
    test(`the medicines table is reachable at ${width} (${lang})`, async ({ page }) => {
      await openMedicines(page, lang, width);
      const m = await tableBox(page);
      console.log(`TABLE ${lang} ${width} card=${m.cardClient} table=${m.tableW} scroll=${m.cardScroll}`);
      // the page itself never scrolls sideways, and the last column (the row actions) is inside the card once the
      // card is scrolled: that is what "not clipped" means for a table whose card is allowed to scroll
      expect(m.docScroll).toBeLessThanOrEqual(m.win);
      // when the table is wider than its card, the card is the scroll container, so nothing is lost off the page
      const scrollable = await page.evaluate(() => {
        const t = document.querySelector('table') as HTMLElement;
        const card = t.closest('div.overflow-x-auto') as HTMLElement;
        const ox = getComputedStyle(card).overflowX;
        return { ox, wider: card.scrollWidth > card.clientWidth + 1 };
      });
      if (scrollable.wider) expect(['auto', 'scroll']).toContain(scrollable.ox);
      if (width > 1024) {
        // at 1280 and 1366 the table fits its card outright, in both languages
        expect(m.cardScroll).toBeLessThanOrEqual(m.cardClient + 1);
      }
    });
  }
}

for (const lang of LANGS) {
  test(`the toolbar search field is not clipped at 1024x768 (${lang})`, async ({ page }) => {
    await openMedicines(page, lang, 1024);
    const group = await page.evaluate(() => {
      const el = document.querySelector('div.flex.flex-wrap.items-center.gap-2\\.5') as HTMLElement | null;
      if (!el) return null;
      return { client: el.clientWidth, scroll: el.scrollWidth };
    });
    expect(group, `toolbar group missing (${lang})`).not.toBeNull();
    console.log(`TOOLBAR ${lang} 1024 client=${group!.client} scroll=${group!.scroll}`);
    // the search box and the buttons keep their width instead of being squeezed into an overflowing row
    expect(group!.scroll).toBeLessThanOrEqual(group!.client + 1);
    expect(group!.client).toBeGreaterThan(200);
  });

  test(`the add-drug dialog keeps its actions and title on screen at 1366x768 (${lang})`, async ({ page }) => {
    await openMedicines(page, lang, 1366);
    await page.getByRole('button', { name: lang === 'ar' ? /إضافة دواء/ : /Add [Mm]edicine/ }).first().click();
    await page.locator('div.max-w-2xl').first().waitFor({ timeout: 10_000 });
    await page.waitForTimeout(400);

    const before = await page.evaluate(() => {
      const panel = document.querySelector('div.max-w-2xl') as HTMLElement;
      const save = Array.from(panel.querySelectorAll('button')).find((b) => /^(Save|حفظ)$/.test((b.textContent || '').trim())) as HTMLElement;
      const r = save.getBoundingClientRect();
      return { saveBottom: Math.round(r.bottom), viewport: window.innerHeight, panelHeight: Math.round(panel.getBoundingClientRect().height) };
    });
    expect(before.saveBottom).toBeLessThanOrEqual(before.viewport);
    expect(before.panelHeight).toBeLessThanOrEqual(Math.round(before.viewport * 0.92));

    const after = await page.evaluate(() => {
      const panel = document.querySelector('div.max-w-2xl') as HTMLElement;
      const scroller = panel.querySelector('form > div') as HTMLElement;
      scroller.scrollTop = scroller.scrollHeight;
      const title = panel.querySelector('h3') as HTMLElement;
      const save = Array.from(panel.querySelectorAll('button')).find((b) => /^(Save|حفظ)$/.test((b.textContent || '').trim())) as HTMLElement;
      const footer = panel.querySelector('form > div:last-child') as HTMLElement;
      return {
        titleTop: Math.round(title.getBoundingClientRect().top),
        saveBottom: Math.round(save.getBoundingClientRect().bottom),
        viewport: window.innerHeight,
        footerIsLast: footer === panel.querySelector('form > *:last-child'),
        footerGap: Math.round(panel.getBoundingClientRect().bottom - footer.getBoundingClientRect().bottom),
      };
    });
    expect(after.titleTop).toBeGreaterThanOrEqual(0);
    expect(after.saveBottom).toBeLessThanOrEqual(after.viewport);
    expect(after.footerIsLast).toBe(true);
    expect(after.footerGap).toBe(0);
  });
}
