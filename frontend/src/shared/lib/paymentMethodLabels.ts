/** One table for every payment method the app can store, in both languages.
 *
 * A method printed on a slip, a customer's statement or an exported sheet used to come from a local map in each
 * place, and each map was missing different methods: the shift slip printed `bank_transfer` raw, the customer
 * statement had no credit and spelled InstaPay differently from everywhere else. A method added to the domain now
 * fails `paymentMethodLabels.test.ts` instead of reaching a customer's paper in English.
 */
export const PAYMENT_METHOD_LABELS: Record<string, { en: string; ar: string }> = {
  cash: { en: 'Cash', ar: 'نقدي' },
  bank: { en: 'Bank', ar: 'بنك' },
  bank_transfer: { en: 'Bank transfer', ar: 'تحويل بنكي' },
  card: { en: 'Card', ar: 'بطاقة' },
  instapay: { en: 'InstaPay', ar: 'إنستاباي' },
  wallet: { en: 'Wallet', ar: 'محفظة' },
  credit: { en: 'Credit', ar: 'آجل' },
  insurance: { en: 'Insurance', ar: 'تأمين' },
};

/** The methods a payment can carry. A new one is added here and to the table above, and the test fails until both. */
export const PAYMENT_METHODS = ['cash', 'bank', 'bank_transfer', 'card', 'instapay', 'wallet', 'credit', 'insurance'] as const;

export const paymentMethodLabel = (method: string, lang: string): string =>
  PAYMENT_METHOD_LABELS[method]?.[lang === 'ar' ? 'ar' : 'en'] ?? method;
