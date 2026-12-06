import { describe, expect, it } from 'vitest';
import { discountCapFor } from '@/modules/pos/pages/POSPage';

// The server's enforce_discount_caps: assistant (and the retired "cashier" name) 10%, pharmacist and the retired
// shift/inventory manager names 20%, the owner no cap. The till must hold the same line: a cap that is too strict
// refuses a discount the server would take, and the cashier's only way out is to call an admin.
describe('the till\'s discount cap follows the server\'s roles', () => {
  it('caps an assistant at 10%', () => {
    expect(discountCapFor('assistant')).toBe(10);
    expect(discountCapFor('cashier')).toBe(10);
    expect(discountCapFor(undefined)).toBe(10);
  });

  it('caps a pharmacist at 20%, under every name the server answers to', () => {
    expect(discountCapFor('pharmacist')).toBe(20);
    expect(discountCapFor('shift_manager')).toBe(20); // the server gives a shift manager a pharmacist's 20%
    expect(discountCapFor('inventory_manager')).toBe(20);
  });

  it('leaves the owner uncapped', () => {
    expect(discountCapFor('admin')).toBe(100);
    expect(discountCapFor('owner')).toBe(100);
  });
});
