// Shared computer: each person keeps their own unfinished POS work (open invoice tabs and held carts).
// The POS page reads fixed localStorage keys. On a user change we move the leaving user's drafts to
// per-user keys and bring back the arriving user's, so nobody sees or sells another person's cart.
export const DRAFT_KEYS = ['pharmacore_pos_tabs_v2', 'pharmacore_held_carts'];

const slot = (userId: number, key: string) => `pharmacore_draft_u${userId}_${key}`;

export function stashDrafts(userId: number | null | undefined) {
  for (const key of DRAFT_KEYS) {
    const v = localStorage.getItem(key);
    if (userId != null && v != null) localStorage.setItem(slot(userId, key), v);
    localStorage.removeItem(key);
  }
}

export function restoreDrafts(userId: number | null | undefined) {
  for (const key of DRAFT_KEYS) {
    localStorage.removeItem(key);
    if (userId == null) continue;
    const v = localStorage.getItem(slot(userId, key));
    if (v != null) {
      localStorage.setItem(key, v);
      localStorage.removeItem(slot(userId, key));
    }
  }
}
