/** Local calendar date as YYYY-MM-DD, from the device clock. toISOString() gives the UTC day, which is
 * yesterday for the first 2-3 hours after midnight in Egypt (UTC+2, UTC+3 in summer time) and would hide
 * today's sales.
 *
 * This is the DEVICE calendar day, not PHARMACORE_TZ: the backend decides its business day in the pharmacy
 * timezone (app/core/clock.py), so a terminal set to another timezone disagrees with it near midnight.
 * Set every POS terminal and server to the pharmacy timezone (docs/operations/desktop-guide.md). */
export function localIsoDate(d: Date = new Date()): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function localIsoMonth(d: Date = new Date()): string {
  return localIsoDate(d).slice(0, 7);
}
