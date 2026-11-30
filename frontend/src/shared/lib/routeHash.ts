import { PageId } from '@/shared/types';

/**
 * The pages the app can address in the URL. Kept next to the router's PageId union so a new page
 * cannot be added without appearing here (the type below fails to compile if one is missing).
 */
export const HASH_PAGES = [
  'dashboard',
  'medicines',
  'pos',
  'inventory',
  'expirations',
  'suppliers',
  'customers',
  'finance',
  'employees',
  'shifts',
  'hours',
  'advances',
  'rota',
  'reports',
  'notifications',
  'barcodes',
  'branches',
  'security',
  'settings',
  'digest',
  'ledger',
  'payroll',
  'transfers',
  'stockledger',
  'recalls',
  'insurance',
  'delivery',
  'controlled',
] as const satisfies readonly PageId[];

// Every PageId must be listed above: adding a page to the union without adding it here breaks this type.
type MissingPages = Exclude<PageId, (typeof HASH_PAGES)[number]>;
const _everyPageIsAddressable: MissingPages extends never ? true : never = true;
void _everyPageIsAddressable;

const PAGE_SET: ReadonlySet<string> = new Set<string>(HASH_PAGES);

/**
 * Read the page out of a location hash. Accepts '#/pos', '#pos' and '#/pos?x=1'.
 * Returns null for an empty hash or anything that is not a known page, so a stale or hand-edited
 * link falls back to the normal first page instead of rendering a blank screen.
 */
export function pageFromHash(hash: string): PageId | null {
  const raw = hash.trim().replace(/^#\/?/, '').split('?')[0].split('&')[0].trim().toLowerCase();
  if (!raw) return null;
  return PAGE_SET.has(raw) ? (raw as PageId) : null;
}

/** The hash a page lives at: '#/pos'. */
export function hashForPage(page: PageId): string {
  return `#/${page}`;
}

/**
 * Point the address bar at a page. pushState keeps the browser back button working across pages
 * without firing a hashchange event, so the caller stays the single source of the change.
 */
export function writePageHash(page: PageId, mode: 'push' | 'replace' = 'push'): void {
  if (typeof window === 'undefined') return;
  const next = hashForPage(page);
  if (window.location.hash === next) return;
  try {
    const url = `${window.location.pathname}${window.location.search}${next}`;
    if (mode === 'replace') window.history.replaceState(null, '', url);
    else window.history.pushState(null, '', url);
  } catch {
    // A sandboxed webview can refuse history writes; the app still works, the URL just does not follow.
    window.location.hash = next;
  }
}

/** Drop the page from the URL (sign-out): the next person must not land on the last page. */
export function clearPageHash(): void {
  if (typeof window === 'undefined') return;
  if (!window.location.hash) return;
  try {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
  } catch {
    window.location.hash = '';
  }
}
