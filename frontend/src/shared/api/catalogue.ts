import { fetchAllMedicines } from './api';

/**
 * One catalogue load per branch, shared by every screen that asks for it.
 *
 * Two things went wrong without this. React StrictMode mounts an effect twice in development, so the till
 * downloaded the whole catalogue twice (20 page requests instead of the 11 a production build makes). And the
 * app could only start loading when the cashier opened the till, so the first scan waited for all 11 pages.
 *
 * This is not a price cache. Nothing here is refreshed behind the till's back: `force` is the only way to
 * replace a loaded list, and the till passes it on the paths that deliberately re-read prices (a resumed
 * sale). Holding the list from sign-in is not older than what the till used to hold for a whole shift - it
 * is a few seconds fresher.
 */
type Snapshot = { rows: any[]; at: number };
const loaded = new Map<number, Snapshot>();
const running = new Map<number, Promise<any[]>>();

/** The catalogue already in hand for a branch, or null when nothing has been loaded yet. */
export function catalogueSnapshot<T = any>(branchId: number): T[] | null {
  const hit = loaded.get(branchId);
  return hit ? (hit.rows as T[]) : null;
}

/** When the list in hand was read. Screens that must not quote an old price can check it. */
export function catalogueLoadedAt(branchId: number): number | null {
  return loaded.get(branchId)?.at ?? null;
}

/**
 * The catalogue for a branch. Callers that arrive while a load is running join that load instead of starting
 * a second one; callers that arrive after it finished get the same list. `force` starts a fresh read.
 */
export function loadCatalogue<T = any>(branchId: number, opts: { force?: boolean } = {}): Promise<T[]> {
  if (!opts.force) {
    const hit = loaded.get(branchId);
    if (hit) return Promise.resolve(hit.rows as T[]);
  }
  const inFlight = running.get(branchId);
  if (inFlight && !opts.force) return inFlight as Promise<T[]>;
  // view=pos: the till does not read the per-batch list (29% of the payload). The returns screen asks for its
  // own rows with the default view, so it still gets its batches.
  const run = fetchAllMedicines<any>(`branch_id=${branchId}&view=pos`).then((rows) => {
    loaded.set(branchId, { rows, at: Date.now() });
    return rows;
  });
  running.set(branchId, run);
  const settle = () => {
    if (running.get(branchId) === run) running.delete(branchId);
  };
  run.then(settle, settle);
  return run as Promise<T[]>;
}

/** Drop what is held for a branch (or every branch): used on sign-out and between tests. */
export function forgetCatalogue(branchId?: number) {
  if (branchId === undefined) {
    loaded.clear();
    running.clear();
    return;
  }
  loaded.delete(branchId);
  running.delete(branchId);
}
