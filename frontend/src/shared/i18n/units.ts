/** A count has to say what it counts.
 *
 * The customer's purchase history and the refill radar printed «بنادول × 5», and 5 boxes and 5 strips are two
 * different things to the pharmacist reading it. Arabic counts change the noun with the number (1, 2, 3-10, 11+),
 * so the phrase comes from the same helper the day counts use.
 */
import { ArabicCountForms, arCountPhrase } from '@/shared/i18n/arabicCount';

export const AR_BOXES: ArabicCountForms = { one: 'علبة', two: 'علبتين', few: 'علب', many: 'علبة' };
export const AR_STRIPS: ArabicCountForms = { one: 'شريط', two: 'شريطين', few: 'شرايط', many: 'شريط' };
export const AR_TABLETS: ArabicCountForms = { one: 'قرص', two: 'قرصين', few: 'أقراص', many: 'قرص' };

const AR_FORMS: Record<string, ArabicCountForms> = { box: AR_BOXES, strip: AR_STRIPS, tablet: AR_TABLETS };
const EN_ONE: Record<string, string> = { box: 'box', strip: 'strip', tablet: 'tablet' };
const EN_MANY: Record<string, string> = { box: 'boxes', strip: 'strips', tablet: 'tablets' };

/** «٣ علب» / «علبتين» / "3 boxes" / "1 box". An unknown unit falls back to boxes, which is what a line is in. */
export function unitQty(qty: number, unit: string | null | undefined, lang: string, fmt: (n: number) => string): string {
  const key = (unit || 'box').toLowerCase();
  if (lang === 'ar') return arCountPhrase(qty, AR_FORMS[key] || AR_BOXES, fmt);
  return `${fmt(qty)} ${qty === 1 ? (EN_ONE[key] || key) : (EN_MANY[key] || key)}`;
}
