import { localIsoDate } from '@/shared/i18n/localDate';
import { localizeDigits, type Lang } from '@/shared/i18n/i18n';

export type ExpiryHint = 'ok' | 'near' | 'expired';

/** Compare a batch expiry (YYYY-MM-DD) with today. `near` means within `nearDays` days. Hint only, never blocks a sale. */
export function expiryHint(expiry: string | null | undefined, nearDays: number, today: string = localIsoDate()): ExpiryHint {
  if (!expiry) return 'ok';
  const e = Date.parse(expiry.slice(0, 10) + 'T00:00:00Z');
  const t = Date.parse(today.slice(0, 10) + 'T00:00:00Z');
  if (Number.isNaN(e) || Number.isNaN(t)) return 'ok';
  const days = Math.round((e - t) / 86400000);
  if (days < 0) return 'expired';
  return days <= nearDays ? 'near' : 'ok';
}

export const DEFAULT_NEAR_EXPIRY_DAYS = 60;

/** Nearest expiry as YYYY-MM; Arabic-Indic digits in Arabic, kept left-to-right so the month stays after the year. */
export const expiryText = (e: string | null | undefined, lang: Lang) => (e ? (lang === 'ar' ? `\u2066${localizeDigits(e.slice(0, 7), lang)}\u2069` : e.slice(0, 7)) : '-');
