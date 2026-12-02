/** Customer name for the UI language. `typed` is the sale's customer_name: the registered English name or a
 *  walk-in name the cashier typed, which must never be replaced. Arabic UI shows the registered Arabic name. */
export const nameFor = (lang: string, en = '', ar = '', typed = ''): string =>
  lang === 'ar' && ar && (!typed || typed === en) ? ar : typed || (lang === 'ar' ? ar || en : en || ar);

export const customerDisplayName = (s: { customer_name?: string; customer_name_en?: string; customer_name_ar?: string }, lang: string): string =>
  nameFor(lang, s.customer_name_en, s.customer_name_ar, s.customer_name);

export const customerRecordName = (c: { name_en?: string; name_ar?: string }, lang: string): string => nameFor(lang, c.name_en, c.name_ar);
