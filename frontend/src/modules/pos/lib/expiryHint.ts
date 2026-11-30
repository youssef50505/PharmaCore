import { localIsoDate } from '@/shared/i18n/localDate';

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

/** Batch expiry shown as YYYY-MM. */
export const expiryText = (m: { nearest_expiry?: string | null }) => (m.nearest_expiry ? m.nearest_expiry.slice(0, 7) : '-');
