import { describe, expect, it } from 'vitest';
import { ERROR_MESSAGES } from './errorMessages';

const ARABIC = /[\u0600-\u06FF]/;

describe('the Arabic line for a refusal', () => {
  it('says something in both languages for every code it covers', () => {
    for (const [code, message] of Object.entries(ERROR_MESSAGES)) {
      expect(message.ar.trim(), `${code} has no Arabic line`).not.toBe('');
      expect(message.en.trim(), `${code} has no English line`).not.toBe('');
    }
  });

  it('says the return refusals the cashier meets at the counter', () => {
    for (const code of ['return_method_not_honoured', 'refund_method_invalid', 'return_quantity_exceeds', 'branch_forbidden']) {
      const m = ERROR_MESSAGES[code];
      expect(m, `${code} has no till line, so the cashier gets whatever the server sent or nothing`).toBeTruthy();
      expect(ARABIC.test(m.ar), `${code} is not Arabic`).toBe(true);
      expect(m.ar, `${code} carries a Latin word inside the Arabic sentence`).not.toMatch(/[A-Za-z]{3,}/);
    }
    // a method the invoice cannot honour is not "that is not valid": the cashier is told what to send instead
    expect(ERROR_MESSAGES.return_method_not_honoured.ar).toContain('ابعت الطريقة');
  });

  it('is Arabic, not the English sentence copied into the Arabic field', () => {
    const notArabic = Object.entries(ERROR_MESSAGES)
      .filter(([, m]) => !ARABIC.test(m.ar))
      .map(([code]) => code);
    expect(notArabic).toEqual([]);
  });
});

describe('the price refusals', () => {
  it('say the owner is the one who approves, in Arabic and in English', () => {
    expect(ERROR_MESSAGES.price_change_needs_approval.ar).toContain('الموافقة');
    expect(ERROR_MESSAGES.price_change_needs_owner.ar).toContain('كلّم المالك');
    expect(ERROR_MESSAGES.price_change_needs_owner.en).toContain('owner');
  });
});
