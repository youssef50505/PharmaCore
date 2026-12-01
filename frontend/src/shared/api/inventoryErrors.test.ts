import { describe, expect, it } from 'vitest';
import { INVENTORY_ERRORS } from './inventoryErrors';

describe('inventory error catalog', () => {
  it('has an Arabic and an English sentence for every code, no emdash', () => {
    for (const [code, [ar, en]] of Object.entries(INVENTORY_ERRORS)) {
      expect(ar, code).toMatch(/[\u0600-\u06FF]/);
      expect(en, code).toMatch(/[A-Za-z]/);
      expect(ar + en).not.toMatch(/\u2014/);
    }
  });
});
