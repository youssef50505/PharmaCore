import type { Lang } from './i18n';

/** One place for dates and times in the UI: Arabic-Indic digits in Arabic, Latin (en-GB, 24h) in English. */
const loc = (lang: Lang) => (lang === 'ar' ? 'ar-EG' : 'en-GB');
const toDate = (v: string | number | Date | null | undefined) => {
  if (v === null || v === undefined || v === '') return null;
  // a bare YYYY-MM-DD is a calendar day: parse it as local, not UTC, so it never shows the previous day
  const d = v instanceof Date ? v : typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) ? new Date(`${v}T00:00:00`) : new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
};

export function formatDate(v: string | number | Date | null | undefined, lang: Lang = 'en'): string {
  const d = toDate(v);
  return d ? d.toLocaleDateString(loc(lang), { year: 'numeric', month: '2-digit', day: '2-digit' }) : '-';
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
