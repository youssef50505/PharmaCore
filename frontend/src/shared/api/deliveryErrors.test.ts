import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { DELIVERY_ERRORS } from './deliveryErrors';

describe('delivery error catalog', () => {
  it('has an Arabic and an English sentence for every code, no emdash', () => {
    for (const [code, [ar, en]] of Object.entries(DELIVERY_ERRORS)) {
      expect(ar, code).toMatch(/[\u0600-\u06FF]/);
      expect(en, code).toMatch(/[A-Za-z]/);
      expect(ar + en).not.toMatch(/\u2014/);
    }
  });
  it('covers every delivery code the backend defines', () => {
    const src = readFileSync('../backend/app/core/error_codes.py', 'utf8');
    const codes = [...src.matchAll(/^\s+"((?:delivery|driver)_[a-z_]+|not_a_delivery_order|remittance_exceeds_collected|collect_at_door_not_delivery)":/gm)].map((m) => m[1]);
    const handled = new Set([...Object.keys(DELIVERY_ERRORS), 'delivery_not_delivered', 'delivery_no_cash_due', 'delivery_cash_not_remitted']);
    expect(codes.filter((c) => !handled.has(c))).toEqual([]);
  });
});
