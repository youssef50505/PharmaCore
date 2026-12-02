/** Name to print for a sale's customer. `customer_name` is the registered English name (or a typed walk-in name);
 *  in Arabic show the registered Arabic name, but never replace a name the cashier typed by hand. */
export function customerDisplayName(
  s: { customer_name?: string; customer_name_en?: string; customer_name_ar?: string },
  lang: string,
): string {
  const typed = s.customer_name || '';
  if (lang === 'ar' && s.customer_name_ar && (!typed || typed === s.customer_name_en)) return s.customer_name_ar;
  return typed || (lang === 'ar' ? s.customer_name_ar : s.customer_name_en) || s.customer_name_en || s.customer_name_ar || '';
}
