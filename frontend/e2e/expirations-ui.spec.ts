import { test, expect, Page } from '@playwright/test';

// Expirations page click-through (page 9, UI angle), English and Arabic. Needs the demo database.
// Cases: EXP-UI-01 cards and counts, EXP-UI-02 search, EXP-UI-03 branch selector, EXP-UI-04 confirm cancel,
// EXP-UI-05 PDF button, EXP-UI-06 phone width, EXP-UI-07 cashier has no page, EXP-UI-08 return and dispose (mutates, runs last).

type Lang = 'en' | 'ar';
const T = {
  en: { user: 'Username', pass: 'Password', go: /Sign In/i, search: /Search batches/, empty: 'No batches in this expiration bucket.', ret: 'Return', dis: 'Dispose', cDis: 'Confirm disposing', cRet: 'Confirm returning' },
  ar: { user: 'اسم المستخدم', pass: 'كلمة المرور', go: /دخول/, search: /بحث في التشغيلات/, empty: 'لا توجد تشغيلات في هذه الفئة', ret: 'مرتجع للمورد', dis: 'إعدام', cDis: 'Confirm disposing', cRet: 'Confirm returning' },
};

async function open(page: Page, lang: Lang, user = 'admin', pw = 'admin123') {
  await page.addInitScript((l) => { localStorage.setItem('pharmacore_lang', l); localStorage.setItem('pharmacore_theme', 'light'); }, lang);
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill(user);
  await page.locator('input[type="password"]').first().fill(pw);
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await page.evaluate(() => { location.hash = '#/expirations'; });
  await page.reload();
  await expect(page.getByRole('navigation')).toBeVisible();
  await expect(page.locator('button.rounded-2xl')).toHaveCount(4);
}

// The page localizes numbers to the screen language (Arabic-Indic digits in AR).
const AR_DIGITS = '٠١٢٣٤٥٦٧٨٩';
const toDigits = (s: string, lang: Lang) => (lang === 'ar' ? s.replace(/\d/g, (d) => AR_DIGITS[Number(d)]) : s);
const toAscii = (s: string) => s.replace(/[٠-٩]/g, (d) => String(AR_DIGITS.indexOf(d)));

async function counts(page: Page) {
  const token = await page.evaluate(() => Object.values(localStorage).find((v) => typeof v === 'string' && v.split('.').length === 3) as string);
  const r = await page.request.get('/api/expirations', { headers: { Authorization: `Bearer ${token}` } });
  return (await r.json()).counts as Record<string, number>;
}

// The safe-bucket rows the API returns for one branch (or for all branches when branchId is omitted),
// in the order the page renders them, so a test can compare row identity instead of two numbers.
async function safeRows(page: Page, lang: Lang, branchId?: string) {
  const token = await page.evaluate(() => Object.values(localStorage).find((v) => typeof v === 'string' && v.split('.').length === 3) as string);
  const qs = `?limit=500${branchId ? `&branch_id=${branchId}` : ''}`;
  const r = await page.request.get(`/api/expirations${qs}`, { headers: { Authorization: `Bearer ${token}` } });
  const j = await r.json();
  const rows = (j.buckets?.safe || []) as any[];
  return {
    counts: j.counts as Record<string, number>,
    batches: rows.map((b) => String(b.batch_number)),
    branches: rows.map((b) => String((lang === 'ar' ? b.branch_name_ar : b.branch_name_en) || b.branch_name_en || '')),
  };
}

for (const lang of ['en', 'ar'] as Lang[]) {
  test.describe(`Expirations UI (${lang})`, () => {
    test(`EXP-UI-01 four cards match the API and each opens its bucket (${lang})`, async ({ page }) => {
      await open(page, lang);
      const c = await counts(page);
      const keys = ['expired', 'critical_30', 'warning_90', 'safe'];
      const cards = page.locator('button.rounded-2xl');
      for (let i = 0; i < 4; i++) {
        await expect(cards.nth(i).locator('div.text-2xl')).toHaveText(toDigits(String(c[keys[i]]), lang));
        await cards.nth(i).click();
        const rows = page.locator('tbody tr');
        if (c[keys[i]] === 0) await expect(rows).toHaveCount(1);
        else await expect(rows).toHaveCount(c[keys[i]]);
      }
    });

    test(`EXP-UI-02 search filters, folds spelling, shows the empty state and survives a bucket switch (${lang})`, async ({ page }) => {
      await open(page, lang);
      await page.locator('button.rounded-2xl').nth(3).click();
      const box = page.getByPlaceholder(T[lang].search);
      await box.fill('B2610-M1');
      await expect(page.locator('tbody tr')).toHaveCount(1);
      await box.fill('zzzz-none');
      await expect(page.getByText(T[lang].empty)).toBeVisible();
      await page.locator('button.rounded-2xl').nth(0).click();
      await expect(box).toHaveValue('zzzz-none');
      await box.fill('');
      await expect(page.locator('tbody tr').first()).toBeVisible();
    });

    test(`EXP-UI-03 branch selector reloads cards and rows (${lang})`, async ({ page }) => {
      await open(page, lang);
      const sel = page.locator('select').first();
      const values = await sel.locator('option').evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value));
      expect(values.length).toBeGreaterThan(2);

      const safeCard = page.locator('button.rounded-2xl').nth(3).locator('div.text-2xl');
      const cardSafe = async () => Number(toAscii(await safeCard.innerText()));
      // the batch table is the page's first table; the expiry-discounts panel below it has its own
      const table = page.locator('table').first();
      const shownBatches = async () => (await table.locator('tbody tr td:nth-child(3)').allInnerTexts()).map((s) => s.trim());
      const shownBranches = async () => (await table.locator('tbody tr td:nth-child(2)').allInnerTexts()).map((s) => s.trim());

      // Nothing here compares two counts. The card is held to the API's count for the branch that is
      // selected right now, and the rows are held to that branch's own rows, so a selector that
      // quietly kept the previous branch's data fails on row identity, not on a difference of two numbers.
      const check = async (branchId?: string) => {
        const api = await safeRows(page, lang, branchId);
        await expect.poll(cardSafe).toBe(api.counts.safe);
        await expect.poll(shownBatches).toEqual(api.batches);
        if (api.branches.length) await expect.poll(shownBranches).toEqual(api.branches);
      };

      // The four cards paint zero until the first fetch lands, so the baseline has to be the loaded
      // state: polling here is what stops the pre-fetch zero from being read as "all branches".
      // The safe card is opened first so the rows compared below are the same set that card counts.
      await page.locator('button.rounded-2xl').nth(3).click();
      await check();

      await sel.selectOption(values[1]);
      await check(values[1]);
      await sel.selectOption(values[2]);
      await check(values[2]);
      await sel.selectOption(values[0]);
      await check();
    });

    test(`EXP-UI-04 cancelling the confirm changes nothing (${lang})`, async ({ page }) => {
      await open(page, lang);
      const before = await counts(page);
      let seen = '';
      page.on('dialog', async (d) => { seen = d.message(); await d.dismiss(); });
      const btn = page.locator('tbody tr').first().getByRole('button').nth(1);
      await btn.click();
      await expect.poll(() => seen).not.toBe('');
      expect(await counts(page)).toEqual(before);
    });

    test(`EXP-UI-05 PDF button downloads a PDF (${lang})`, async ({ page }) => {
      await open(page, lang);
      const dl = page.waitForEvent('download', { timeout: 20_000 });
      await page.getByRole('button', { name: lang === 'en' ? 'Expiration Report PDF' : 'تقرير الصلاحيات PDF' }).click();
      const file = await dl;
      expect(file.suggestedFilename()).toMatch(/\.pdf$/i);
    });

    test(`EXP-UI-06 phone width keeps the page from scrolling sideways (${lang})`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page, lang);
      await page.locator('button.rounded-2xl').nth(3).click();
      const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(over).toBeLessThanOrEqual(1);
    });
  });
}

test('EXP-UI-07 cashier has no Expirations page', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill('cashier');
  await page.locator('input[type="password"]').first().fill('cash123');
  await page.locator('form button[type="submit"]').click();
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('navigation').getByText('Expirations (FEFO)', { exact: true })).toHaveCount(0);
});

test.describe.serial('EXP-UI-08 actions (mutate the demo database, keep last)', () => {
  test('return then dispose the two seeded expired batches, English', async ({ page }) => {
    await open(page, 'en');
    const dialogs: string[] = [];
    page.on('dialog', async (d) => { dialogs.push(d.message()); await d.accept(); });
    const before = await counts(page);
    await page.locator('tbody tr').first().getByRole('button').first().click();
    await expect(page.getByText('Batch returned to supplier')).toBeVisible();
    await page.locator('tbody tr').first().getByRole('button').nth(1).click();
    await expect(page.getByText('Batch marked disposed')).toBeVisible();
    await expect(page.getByText(T.en.empty)).toBeVisible();
    expect((await counts(page)).expired).toBe(before.expired - 2);
    expect(dialogs[0]).toContain(T.en.cRet);
    expect(dialogs[1]).toContain(T.en.cDis);
  });
});
