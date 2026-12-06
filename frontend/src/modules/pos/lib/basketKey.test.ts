import { describe, expect, it } from 'vitest';
import { basketKey } from '@/modules/pos/pages/POSPage';

const basket = (over: object = {}) => ({ branch_id: 1, items: [{ medicine_id: 10, quantity: 1, unit: 'box', unit_price: 30 }], amount_paid: 30, ...over });

describe('basketKey: one Idempotency-Key per basket', () => {
  it('gives the same key to the same basket, so a retry or a restored draft replays instead of selling twice', () => {
    expect(basketKey('s1', basket())).toBe(basketKey('s1', basket()));
  });

  it('gives a new key the moment the basket changes, so a new basket is never refused for an old one', () => {
    expect(basketKey('s1', basket())).not.toBe(basketKey('s1', basket({ amount_paid: 31 })));
    expect(basketKey('s1', basket())).not.toBe(basketKey('s1', basket({ items: [{ medicine_id: 10, quantity: 2, unit: 'box', unit_price: 30 }] })));
  });

  it('gives a new key after the salt rotates, so the same basket rung again is a second sale', () => {
    expect(basketKey('s1', basket())).not.toBe(basketKey('s2', basket()));
  });
});
