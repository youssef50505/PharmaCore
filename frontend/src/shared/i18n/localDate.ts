/** Local calendar date as YYYY-MM-DD. toISOString() gives the UTC day, which is yesterday for the first
 * 2-3 hours after midnight in Egypt (UTC+2, UTC+3 in summer time) and would hide today's sales. */
export function localIsoDate(d: Date = new Date()): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function localIsoMonth(d: Date = new Date()): string {
  return localIsoDate(d).slice(0, 7);
}
