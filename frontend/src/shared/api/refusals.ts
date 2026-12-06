import { DELIVERY_ERRORS } from './deliveryErrors';
import { ERROR_MESSAGES } from './errorMessages';
import { INVENTORY_ERRORS } from './inventoryErrors';

/** Which screen is asking. One code can mean different things on different screens, so the caller says who it is. */
export type RefusalScope = 'pos' | 'inventory' | 'delivery';

/**
 * The till's own refusals, [Arabic, English] per server code.
 *
 * The same code is written once per area today, and the area maps were applied unconditionally, so the
 * inventory wording won everywhere - including at the counter, where it states something untrue:
 * `medicine_not_found` became "no medicine has this barcode" for a barcode nobody scanned (the medicine
 * was stopped while it sat in the cart, #1471), and `stock_insufficient` became a sentence about one
 * batch on a sale that is short across every batch and unit together (#1493).
 */
export const POS_ERRORS: Record<string, [string, string]> = {
  medicine_not_found: [
    'الدواء ده مش متاح للبيع دلوقتي (متوقف أو اتشال من الكتالوج). اعمل تحديث لقائمة الأدوية وشيل السطر من السلة.',
    'This medicine is not for sale right now (stopped or removed from the catalogue). Refresh the medicine list and remove the line.',
  ],
  held_invoice_decided: [
    'الفاتورة دي اتفتحت على جهاز تاني. اعمل تحديث لقائمة الفواتير المعلقة.',
    'Another till took this slip. Refresh the held list.',
  ],
};

const SCREEN_ERRORS: Record<RefusalScope, Record<string, [string, string]>> = {
  pos: POS_ERRORS,
  inventory: INVENTORY_ERRORS,
  delivery: DELIVERY_ERRORS,
};

const ARABIC = /[\u0600-\u06FF]/;

/**
 * The sentence for one refusal, resolved per (code, screen).
 *
 * Order: the screen's own wording, then a sentence the server built for this exact refusal (it carries the
 * record's own name and count, which no fixed wording can), then the shared area maps, then the generic
 * dictionary. A caller that names no screen keeps the chain it has always had, so no other screen's wording
 * changes.
 */
export function refusalText(
  code: string,
  scope: RefusalScope | undefined,
  say: (ar: string, en: string) => string,
  serverDetail = '',
): string | null {
  if (!code) return null;
  const generic = ERROR_MESSAGES[code];
  const msg = generic ? say(generic.ar, generic.en) : null;
  const delivery = DELIVERY_ERRORS[code];
  const inventory = INVENTORY_ERRORS[code];
  if (!scope) {
    if (delivery) return say(delivery[0], delivery[1]);
    if (inventory) return say(inventory[0], inventory[1]);
    return msg;
  }
  const scoped = SCREEN_ERRORS[scope][code];
  if (scoped) return say(scoped[0], scoped[1]);
  if (ARABIC.test(serverDetail)) return serverDetail;
  if (delivery) return say(delivery[0], delivery[1]);
  if (inventory) return say(inventory[0], inventory[1]);
  return msg;
}
