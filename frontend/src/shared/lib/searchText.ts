// Shared client-side search matching. Makes a typed query find the stored text even when the
// spelling differs in the usual Arabic ways: alef forms, yaa / alef maqsura, taa marbuta / haa,
// diacritics, tatweel, Arabic-Indic digits, letter case and extra spaces.

const AR_INDIC = '٠١٢٣٤٥٦٧٨٩';
const PERSIAN = '۰۱۲۳۴۵۶۷۸۹';

export function normalizeSearch(input: unknown): string {
  let s = String(input ?? '');
  s = s.replace(/[٠-٩۰-۹]/g, (d) => {
    const i = AR_INDIC.indexOf(d);
    return String(i >= 0 ? i : PERSIAN.indexOf(d));
  });
  s = s
    .normalize('NFKC')
    .replace(/[\u064B-\u065F\u0670\u06D6-\u06ED]/g, '') // diacritics (tashkeel, dagger alef)
    .replace(/\u0640/g, '') // tatweel
    .replace(/[\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g, '') // direction marks and zero-width characters pasted in
    .replace(/ڤ/g, 'ف') // ڤولتارين is typed as فولتارين
    .replace(/[أإآٱ]/g, 'ا')
    .replace(/[يى]/g, 'ي')
    .replace(/ة/g, 'ه')
    .replace(/ؤ/g, 'و')
    .replace(/ئ/g, 'ي')
    .toLowerCase();
  return s.replace(/\s+/g, ' ').trim();
}

/** True when every word of the query appears in the text (after normalizing both). Empty query matches all. */
export function matchesSearch(text: unknown, query: string): boolean {
  const q = normalizeSearch(query);
  if (!q) return true;
  const hay = normalizeSearch(text);
  return q.split(' ').every((w) => hay.includes(w));
}
