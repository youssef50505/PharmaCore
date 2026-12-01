import type { Lang } from '@/shared/i18n/i18n';

/** Every stock movement type the backend writes (see backend/app/modules/inventory and pos/purchasing). */
const LABELS: Record<string, { en: string; ar: string }> = {
  purchase: { en: 'Purchase', ar: 'شراء' },
  sale: { en: 'Sale', ar: 'بيع' },
  refund: { en: 'Customer return', ar: 'مرتجع عميل' },
  adjustment_in: { en: 'Stock increase', ar: 'زيادة مخزون' },
  adjustment_out: { en: 'Stock decrease', ar: 'خفض مخزون' },
  damage: { en: 'Damaged write-off', ar: 'تالف / مكسور' },
  return_supplier: { en: 'Return to supplier', ar: 'مرتجع للمورد' },
  disposal: { en: 'Disposal', ar: 'إعدام' },
  stocktake: { en: 'Stocktake', ar: 'جرد' },
  transfer_in: { en: 'Transfer in', ar: 'تحويل وارد' },
  transfer_out: { en: 'Transfer out', ar: 'تحويل صادر' },
};

/** Movement type as a readable label in the screen language; an unknown code is shown as it came. */
export function movementTypeLabel(type: string, lang: Lang): string {
  const entry = LABELS[type];
  if (!entry) return type;
  return lang === 'ar' ? entry.ar : entry.en;
}
