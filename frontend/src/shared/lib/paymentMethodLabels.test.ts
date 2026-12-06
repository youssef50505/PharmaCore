import { describe, expect, it } from 'vitest';
import { PAYMENT_METHODS, PAYMENT_METHOD_LABELS, paymentMethodLabel } from './paymentMethodLabels';

// The domain of methods the app can store. A method added to the domain must be added to the table, and this test is
// what fails when it is not: a slip or a customer statement would otherwise print the raw key.
describe('payment method labels', () => {
  it('has both languages for every method in the domain', () => {
    for (const method of PAYMENT_METHODS) {
      const label = PAYMENT_METHOD_LABELS[method];
      expect(label, `${method} has no label`).toBeTruthy();
      expect(label.en.trim(), `${method} has no English label`).not.toBe('');
      expect(label.ar.trim(), `${method} has no Arabic label`).not.toBe('');
      expect(label.en).not.toBe(method);
    }
  });

  it('labels every method the table holds, so the table cannot grow a method the domain does not know', () => {
    expect(Object.keys(PAYMENT_METHOD_LABELS).sort()).toEqual([...PAYMENT_METHODS].sort());
  });

  it('gives the Arabic label in Arabic and falls back to the key for an unknown method', () => {
    expect(paymentMethodLabel('bank_transfer', 'ar')).toBe('تحويل بنكي');
    expect(paymentMethodLabel('bank_transfer', 'en')).toBe('Bank transfer');
    expect(paymentMethodLabel('voucher', 'ar')).toBe('voucher');
  });
});
