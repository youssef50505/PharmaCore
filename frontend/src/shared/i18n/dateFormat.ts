import type { Lang } from '@/shared/i18n/i18n';

/** One place for dates and times in the UI: Arabic-Indic digits in Arabic, Latin (en-GB, 24h) in English. */
const loc = (lang: Lang) => (lang === 'ar' ? 'ar-EG' : 'en-GB');
const toDate = (v: string | number | Date | null | undefined) => {
  if (v === null || v === undefined || v === '') return null;
  // a bare YYYY-MM-DD is a calendar day: parse it as local, not UTC, so it never shows the previous day
  const d = v instanceof Date ? v : typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) ? new Date(`${v}T00:00:00`) : new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
};

const ARABIC_DIGITS = '٠١٢٣٤٥٦٧٨٩';
const toArabicDigits = (s: string) => s.replace(/\d/g, (d) => ARABIC_DIGITS[Number(d)]);

/** The one date formatter. `withTime` adds the clock time ("25/11/2026 14:05"). Empty or invalid input is "-". */
export function formatDate(v: string | number | Date | null | undefined, lang: Lang = 'en', withTime = false): string {
  const d = toDate(v);
  if (!d) return '-';
  // A date is a machine-ordered token, not prose. `toLocaleDateString('ar-EG')` inserts an RLM between the groups,
  // which makes them read right to left inside the RTL paragraph: ٠٦/١٢/٢٠٢٦ printed as ٢٠٢٦/١٢/٠٦, the year on
  // the left, while the English form of the same document read 06/12/2026. So the Arabic date is built from its parts
  // with Arabic-Indic digits and plain slashes, then isolated left-to-right, the way formatMonthKey already does it.
  const day = lang === 'ar'
    ? `\u2066${toArabicDigits(String(d.getDate()).padStart(2, '0'))}/${toArabicDigits(String(d.getMonth() + 1).padStart(2, '0'))}/${toArabicDigits(String(d.getFullYear()))}\u2069`
    : d.toLocaleDateString(loc(lang), { year: 'numeric', month: '2-digit', day: '2-digit' });
  return withTime ? `${day} ${formatTime(d, lang)}` : day;
}

/** A date with its month spelled out ("7 ديسمبر 2026" / "7 Dec 2026"), for paper the customer keeps.
    A slash-separated number run is read from the right in Arabic: the printed slip showed the same sale as
    ٢٠٧/١٢/٢٠٢٦ on the Arabic copy and 07/12/2026 on the English one, and the owner read the Arabic one back as
    year-month-day. A month name cannot be read the other way, and both languages then print day, month, year. */
export function formatDateLong(v: string | number | Date | null | undefined, lang: Lang = 'en'): string {
  const d = toDate(v);
  if (!d) return '-';
  return d.toLocaleDateString(lang === 'ar' ? 'ar-EG' : 'en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}

/** Clock times stored as bare "HH:MM" strings (rota slots). Same locales as formatTime; unparseable input passes through. */
export function formatHM(v: string, lang: Lang = 'en'): string {
  const m = /^(\d{1,2}):(\d{2})/.exec(v || '');
  if (!m) return v || '-';
  const d = new Date();
  d.setHours(Number(m[1]), Number(m[2]), 0, 0);
  return formatTime(d, lang);
}

export function formatTime(v: string | number | Date | null | undefined, lang: Lang = 'en'): string {
  const d = toDate(v);
  return d ? d.toLocaleTimeString(loc(lang), { hour: '2-digit', minute: '2-digit' }) : '-';
}

export function formatDateTime(v: string | number | Date | null | undefined, lang: Lang = 'en', short = false): string {
  const d = toDate(v);
  if (!d) return '-';
  return short
    ? d.toLocaleString(loc(lang), { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
    : `${formatDate(d, lang)} ${formatTime(d, lang)}`;
}

/** A bare YYYY-MM month shown as "November 2026" / "نوفمبر ٢٠٢٦". Anything not YYYY-MM comes back as-is. */
export function formatMonth(v: string | null | undefined, lang: Lang = 'en'): string {
  if (!v || !/^\d{4}-\d{2}$/.test(v)) return v || '-';
  return new Date(`${v}-01T00:00:00`).toLocaleDateString(loc(lang), { year: 'numeric', month: 'long' });
}

/** A report month key ("2026-11") in the UI digit style: Arabic-Indic digits in the Arabic UI. */
export function formatMonthKey(month: string, lang: Lang = 'en'): string {
  // isolated left-to-right so the year stays before the month inside RTL text
  return lang === 'ar' ? `\u2066${toArabicDigits(month)}\u2069` : month;
}

/** Worked time as "7h 05m" / "٧س ٠٥د". Rounds to whole minutes first, so 1.9999 hours is "2h 00m", never "1h 60m". */
export function formatHoursMin(hours: number | null | undefined, lang: Lang = 'en'): string {
  const totalMinutes = Math.max(0, Math.round(Number(hours || 0) * 60));
  const mm = String(totalMinutes % 60).padStart(2, '0');
  const h = Math.floor(totalMinutes / 60);
  return lang === 'ar' ? toArabicDigits(`${h}س ${mm}د`) : `${h}h ${mm}m`;
}
