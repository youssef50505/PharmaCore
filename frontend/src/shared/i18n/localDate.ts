/** Local calendar date as YYYY-MM-DD. toISOString() gives the UTC day, which is yesterday for the first
 * 2-3 hours after midnight in Egypt (UTC+2, UTC+3 in summer time) and would hide today's sales. */
export function localIsoDate(d: Date = new Date()): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function localIsoMonth(d: Date = new Date()): string {
  return localIsoDate(d).slice(0, 7);
}

/** Today's calendar date in the pharmacy's business zone (Africa/Cairo), whatever the device clock or zone says.
 * The backend closes days on the same zone (app.core.clock.today). */
export const BUSINESS_TZ = 'Africa/Cairo';
export function businessIsoDate(d: Date = new Date()): string {
  const p = new Intl.DateTimeFormat('en-CA', { timeZone: BUSINESS_TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
  return p; // en-CA formats as YYYY-MM-DD
}

/** First day of the business month containing `d`, as YYYY-MM-DD. */
export function businessMonthStart(d: Date = new Date()): string {
  return `${businessIsoDate(d).slice(0, 7)}-01`;
}

/** The month before the business month containing `d`, as YYYY-MM. */
export function businessPrevMonth(d: Date = new Date()): string {
  const [y, m] = businessIsoDate(d).split('-').map(Number);
  return m === 1 ? `${y - 1}-12` : `${y}-${String(m - 1).padStart(2, '0')}`;
}
