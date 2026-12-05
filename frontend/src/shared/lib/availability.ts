/** What a medicine's availability reads as on a screen.
 *
 * The API floors the box count and sends the tablet total beside it, plus its own low-stock verdict: a medicine
 * holding 25 loose tablets of a 30-tablet box has 0 whole boxes and is not empty, so printing the floored 0 alone
 * reads as "sold out" (#1254). The verdict comes from `is_low_stock`, never from a second comparison here.
 */
import { unitQty } from '@/shared/i18n/units';

export interface AvailabilityFields {
  available_quantity?: number | null;
  available_tablets?: number | null;
  is_low_stock?: boolean;
}

export function availabilityQty(m: AvailabilityFields, lang: string, fmt: (n: number) => string): string {
  const boxes = Number(m.available_quantity ?? 0);
  const tablets = Number(m.available_tablets ?? 0);
  if (boxes > 0 || tablets <= 0) return fmt(boxes);
  return unitQty(tablets, 'tablet', lang, fmt);
}

/** `out` only when nothing sellable is left: tablets are what the shelf holds. */
export function availabilityTone(m: AvailabilityFields): 'out' | 'low' | 'ok' {
  if (Number(m.available_tablets ?? 0) <= 0) return 'out';
  return m.is_low_stock ? 'low' : 'ok';
}
