import { expect, Page } from '@playwright/test';

/**
 * The register's medicine search opens as its own overlay (F2, the بحث button, or "/") and closes with Esc.
 *
 * Every helper here used to type into `div.fixed input[type=text]` and read results from
 * `div.divide-y > div > button.flex-1` on the whole page. Neither locator is tied to the search overlay: any fixed
 * container's text input matched the first, and any divided list matched the second. When a fill landed on an overlay
 * that was on its way out, React re-rendered it back to empty and the fill was swallowed; the test then timed out on
 * the result row and its report showed an empty search dialog, which reads as "the medicine is not in the catalogue"
 * when the query never reached the box. Scoping each step to the dialog, waiting for it to be visible, and asserting
 * the typed value landed inside it makes that failure say what happened.
 */
export const searchDialog = (page: Page) => page.getByTestId('pos-search-dialog');

export const searchResults = (dialog: ReturnType<typeof searchDialog>) =>
  dialog.locator('div.divide-y > div > button.flex-1');

export async function openMedicineSearch(
  page: Page,
  query: string,
  open: (page: Page) => Promise<unknown> = (p) => p.keyboard.press('F2'),
) {
  await open(page);
  const dialog = searchDialog(page);
  await expect(dialog, 'the medicine search dialog did not open').toBeVisible();
  const input = dialog.getByTestId('pos-search-input');
  await expect(input).toBeVisible();
  await input.fill(query);
  // the query has to be in the box that is open now: a fill swallowed by an overlay that was unmounting leaves an
  // empty box, and without this line the next assertion blames the results instead of the fill
  await expect(input, 'the query did not land in the open search dialog').toHaveValue(query);
  return dialog;
}

export async function addItem(page: Page, q = 'Panadol') {
  const dialog = await openMedicineSearch(page, q);
  const first = searchResults(dialog).first();
  await expect(first, `no medicine search result for "${q}"`).toBeVisible({ timeout: 10_000 });
  await first.click();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
}
