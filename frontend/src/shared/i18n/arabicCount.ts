/** Arabic counted nouns change form with the number: 1, 2, 3–10, and 11+ (zero follows 11+).
 *
 * The refill radar used to write «خلال ٣ يوم», which reads as broken Arabic to the pharmacist reading it
 * on the customers page. «يومين» and «يوم» already carry the count, so the numeral is dropped for 1 and 2.
 */
export interface ArabicCountForms {
  one: string;
  two: string;
  few: string;
  many: string;
}

export const AR_DAYS: ArabicCountForms = { one: 'يوم', two: 'يومين', few: 'أيام', many: 'يوم' };

export function arCounted(n: number, forms: ArabicCountForms): string {
  if (n === 1) return forms.one;
  if (n === 2) return forms.two;
  if (n >= 3 && n <= 10) return forms.few;
  return forms.many;
}

/** The phrase a reader sees: «يوم», «يومين», «٣ أيام», «١٢ يوم». */
export function arCountPhrase(n: number, forms: ArabicCountForms, fmt: (n: number) => string): string {
  const word = arCounted(n, forms);
  return n === 1 || n === 2 ? word : `${fmt(n)} ${word}`;
}
