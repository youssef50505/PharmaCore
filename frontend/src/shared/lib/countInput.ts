// Typed quantities for stock counts. The field is plain text so a pharmacist can type with an Arabic or
// English keyboard; this turns what was typed into a whole number or says exactly what is wrong with it.

const AR_INDIC = '٠١٢٣٤٥٦٧٨٩';
const PERSIAN = '۰۱۲۳۴۵۶۷۸۹';

export const MAX_COUNT_UNITS = 100_000_000;

export function digitsToAscii(s: string): string {
  return s.replace(/[٠-٩۰-۹]/g, (d) => {
    const i = AR_INDIC.indexOf(d);
    return String(i >= 0 ? i : PERSIAN.indexOf(d));
  });
}

/** Typed money (EGP): same keyboard freedom as parseCount but decimals allowed. null when not a number. */
export function parseMoney(raw: string): number | null {
  const s = normDigits(raw);
  if (s === '') return null;
  if (!/^[-+]?\d+(\.\d*)?$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

export type CountError = 'invalid' | 'negative' | 'decimal' | 'too_big';
export type CountParse = { empty: true } | { value: number } | { error: CountError };

const normDigits = (raw: string) => digitsToAscii(String(raw ?? '')).replace(/[\s\u200e\u200f\u202a-\u202e]/g, '').replace(/[,٬]/g, '').replace(/[٫]/g, '.').replace(/[−–]/g, '-');

export function parseCount(raw: string, max = MAX_COUNT_UNITS): CountParse {
  const s = normDigits(raw);
  if (s === '') return { empty: true };
  if (!/^[-+]?\d+(\.\d+)?$/.test(s)) return { error: 'invalid' };
  const n = Number(s);
  if (n < 0) return { error: 'negative' };
  if (!Number.isInteger(n)) return { error: 'decimal' };
  if (n > max) return { error: 'too_big' };
  return { value: n };
}

export function countErrorText(e: CountError, pick: (en: string, ar: string) => string, max = MAX_COUNT_UNITS): string {
  switch (e) {
    case 'negative': return pick('A count cannot be negative.', 'الكمية مينفعش تكون بالسالب.');
    case 'decimal': return pick('Use a whole number of units.', 'اكتب عدد صحيح من الوحدات.');
    case 'too_big': return pick(`Too large (max ${max.toLocaleString('en-US')}).`, `كبيرة جدًا (الحد الأقصى ${max.toLocaleString('en-US')}).`);
    default: return pick('Type a number, like 12.', 'اكتب رقم، زي 12.');
  }
}
