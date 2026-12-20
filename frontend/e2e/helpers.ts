import { Page, expect, APIRequestContext } from '@playwright/test';

export async function login(page: Page, username: string, password: string) {
  // these specs assert English UI strings; the app is Arabic-first by default (#289)
  await page.addInitScript(() => localStorage.setItem('pharmacore_lang', 'en'));
  await page.goto('/');
  await page.locator('input[type="text"]').first().fill(username);
  await page.locator('input[type="password"]').first().fill(password);
  await page.getByRole('button', { name: 'Sign In' }).click();
  // logged in once the sidebar navigation appears
  await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
}

export function navItem(page: Page, label: string) {
  return page.getByRole('navigation').getByText(label, { exact: true });
}

/**
 * The till's own medicine list, per branch and paged at the size the cashier's screen uses (`fetchAllMedicines` in
 * `shared/api/api.ts`). A spec that needs a name the cashier can search must take it from here: `/api/medicines`
 * without a branch answers from the whole catalogue, which is a different set, and the search dialog then says
 * «مفيش نتائج» while the log says `element not found` (#2333).
 */
export async function cashierMedicines<T = any>(
  request: APIRequestContext,
  branchId: number,
  headers?: Record<string, string>,
): Promise<T[]> {
  const all: T[] = [];
  for (let offset = 0; ; offset += 500) {
    const page = await (await request.get(`/api/medicines?branch_id=${branchId}&limit=500&offset=${offset}`, { headers })).json();
    if (!Array.isArray(page) || page.length === 0) break;
    all.push(...page);
    if (page.length < 500) break;
  }
  return all;
}

/** Distinct medicine names from the till's list, for specs that type a name into the cashier's search dialog. */
export async function cashierMedicineNames(
  request: APIRequestContext,
  branchId: number,
  headers?: Record<string, string>,
): Promise<string[]> {
  const meds = await cashierMedicines<any>(request, branchId, headers);
  return Array.from(new Set(meds.map((m) => m.name_en).filter(Boolean)));
}

/**
 * The till's names, refusing an empty list. An empty branch is a seed problem, and a spec that then hunts for a name
 * it remembers reports it as "medicine not found" - the wrong cause, in the wrong place (#2333, #2370).
 */
export async function cashierMedicineNamesOrFail(
  request: APIRequestContext,
  branchId: number,
  headers?: Record<string, string>,
): Promise<string[]> {
  const names = await cashierMedicineNames(request, branchId, headers);
  expect(names.length, 'الصيدلية ملهاش أدوية في الـseed').toBeGreaterThan(0);
  return names;
}

/**
 * A medicine the till can sell by the box, with room for `boxes` boxes on the shelf right now.
 *
 * POS-UI-02 types a box count and reads it back, so the item it types on has to have the room to hold that number. The
 * first name in the till's list can be the branch's last box, and the register then cuts the typed quantity for a
 * reason that has nothing to do with the screen under test: the spec reports "expected 2, received 0" and reads as a
 * lost keystroke (#2685). It is not - the shelf was short, and the shelf is the seed's business, not the cart's.
 */
export async function tillMedicineWithRoom<T = any>(
  request: APIRequestContext,
  branchId: number,
  boxes: number,
  headers?: Record<string, string>,
): Promise<any> {
  const meds = await cashierMedicines<any>(request, branchId, headers);
  const roomInBoxes = (m: any) => {
    const perBox = Math.max(1, m.strips_per_box || 1) * Math.max(1, m.tablets_per_strip || 1);
    const pool = m.available_tablets ?? (m.available_quantity || 0) * perBox;
    return Math.floor(pool / perBox);
  };
  const best = meds
    .filter((m) => m.name_en && roomInBoxes(m) >= boxes)
    .sort((a, b) => roomInBoxes(b) - roomInBoxes(a))[0];
  expect(
    best,
    `مفيش دوا في الـseed فيه ${boxes} علب متاحة على الرف، فالتست مش هيقيس اللي هو عايز يقيسه`,
  ).toBeTruthy();
  return best;
}
