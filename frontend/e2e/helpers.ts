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
