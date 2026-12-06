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

  it('is Arabic, not the English sentence copied into the Arabic field', () => {
    const notArabic = Object.entries(ERROR_MESSAGES)
      .filter(([, m]) => !ARABIC.test(m.ar))
      .map(([code]) => code);
    expect(notArabic).toEqual([]);
  });
});
