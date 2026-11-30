/** Parsing for counted quantities typed by people: Arabic digits are accepted, anything that is not a whole
 * number of zero or more is refused (never silently turned into 0, which would write off the stock). */
const AR = '٠١٢٣٤٥٦٧٨٩';
const FA = '۰۱۲۳۴۵۶۷۸۹';

export function toAsciiDigits(text: string): string {
  return text.replace(/[٠-٩۰-۹]/g, (d) => String(AR.includes(d) ? AR.indexOf(d) : FA.indexOf(d))).replace(/[٫,]/g, '.').replace(/\s+/g, '');
}

/** Digits only (a barcode typed on an Arabic keyboard); other characters stay as typed. */
export function arabicDigitsToAscii(text: string): string {
  return text.replace(/[٠-٩۰-۹]/g, (d) => String(AR.includes(d) ? AR.indexOf(d) : FA.indexOf(d)));
}

export type CountParse = { ok: true; value: number } | { ok: false; reason: 'empty' | 'negative' | 'decimal' | 'invalid' | 'too_big' };

export const MAX_COUNT = 100_000_000;

export function parseCount(raw: string): CountParse {
  const t = toAsciiDigits(raw ?? '');
  if (t === '') return { ok: false, reason: 'empty' };
  if (/^-/.test(t)) return { ok: false, reason: 'negative' };
  if (/^\d+[.]\d*$/.test(t) && !/^\d+[.]0*$/.test(t)) return { ok: false, reason: 'decimal' };
  const n = /^\d+[.]0*$/.test(t) ? Number(t.split('.')[0]) : /^\d+$/.test(t) ? Number(t) : NaN;
  if (!Number.isFinite(n)) return { ok: false, reason: 'invalid' };
  if (n > MAX_COUNT) return { ok: false, reason: 'too_big' };
  return { ok: true, value: n };
}

export function countError(reason: Exclude<CountParse, { ok: true }>['reason'], pick: (en: string, ar: string) => string): string {
  switch (reason) {
    case 'negative': return pick('A count cannot be negative.', 'العدد لا يمكن أن يكون سالب.');
    case 'decimal': return pick('Use a whole number (no decimals).', 'اكتب رقم صحيح بدون كسور.');
    case 'too_big': return pick('That number is too large.', 'الرقم كبير أوي.');
    default: return pick('Enter a whole number.', 'اكتب رقم صحيح.');
  }
}
